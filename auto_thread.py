"""Auto-threading replies: in a channel where a bot gives every message a thread of its own, a reply belongs
in the thread of the message it replies to rather than in a thread of its own.

Nothing is configured and nothing is polled: a thread appearing on a message is the event, and a thread on
a reply is what makes the bot act. The thread it belongs in is the one the message it replies to already
has, which is what tells the bot that a channel auto-threads at all. That works for any bot that threads
every message (Needle, https://needle.gg, is one), and needs nothing from it beyond the threads it makes.

Discord has no way to move a message, so the reply is posted in the thread it belongs in and then deleted.
Deleting a message leaves the thread it started behind, so that thread is closed too: locked, so nobody
writes in a thread whose message has gone, and archived, so it leaves the channel's thread list. A webhook
posts the copy under the member's own name and picture, so it reads like the message the member wrote.

Before the move, that thread is locked, so nobody starts writing there, and a button gives the reply's
author OPT_OUT_SECONDS to keep the reply in the channel instead.

A thread's ID is the ID of the message it was started from, so the bot finds a message's thread by looking
up its ID (see discord.Thread.starter_message).
"""
import asyncio

import discord

# How long the reply's own thread stays locked while its author can still keep the reply in the channel
OPT_OUT_SECONDS = 10

LOCK_REASON = "Auto-threading: moving the reply into the thread of the message it replies to"
CLOSE_REASON = "Auto-threading: the reply moved out of this thread"
UNARCHIVE_REASON = "Auto-threading: moving a reply into this thread"
WEBHOOK_REASON = "Auto-threading: posting moved replies as their authors' own messages"
WEBHOOK_NAME = "PauseBot auto-threading"
KEEP_BUTTON = "Keep it here"
PROMPT = ("**Moving your reply into the thread of the message you replied to in {seconds} seconds.** "
          "Press the button to leave it here in {channel} instead.")
KEPT = "Okay, leaving it here."
# What the prompt says once the reply has moved and its thread is locked behind it: a button left there
# would look pressable in a thread nobody can write in, and a link takes whoever finds the thread to the
# reply's new home
MOVED = "Moved into {thread}."
UNABLE = "Sorry, I couldn't move this reply ({reason}), so it stays here."
# What the prompt says when the reply was deleted, by its author or a moderator, before it could move
GONE = "This reply was deleted, so there's nothing to move."
DUPLICATED = ("Sorry, I moved this reply but couldn't delete it from {channel}, so it's in both places "
              "now.")
# Pings above the copy: the reply's author, told it moved, and the thread's own author, if the reply pinged
# them
NEW_REPLY = "{op} you have a new reply."
MOVE_NOTICE = "{author} your reply was moved here from {channel}."

# The webhook the bot posts with in each channel it has moved a reply in, by parent channel ID, and a lock
# per channel so two moves at once don't make two of them
_webhooks = {}
_webhook_locks = {}


def should_move(message):
    """Whether message is a reply from a member, so it belongs in the thread of the message it replies to.
    Whether that one has a thread takes looking it up: see move_reply."""
    reference = message.reference
    if message.guild is None or message.author.bot or reference is None:
        return False
    if reference.message_id is None:
        return False
    # A reply sits in the channel of the message it replies to; a forward of one elsewhere is left be
    return reference.channel_id in (None, message.channel.id)


async def handle_new_thread_safely(thread):
    """Moves the reply a newly started thread was made from, if that's what it is. A failure is printed
    rather than raised, so it can't go unnoticed in the event's background task."""
    try:
        await handle_new_thread(thread)
    except Exception as e:
        print(f"Error moving the reply new thread {thread.id} was started on: {e!r}")


async def handle_new_thread(thread):
    """Moves the reply a newly started thread was made from into the thread of the message it replies to,
    after giving its author a moment to keep it in the channel. Most new threads are nothing to do with
    this: posts in forums, threads a member started, and every message in a channel that doesn't
    auto-thread all leave the bot doing nothing."""
    # A forum post is a thread from the start, and its message is in it rather than in the channel
    if thread.parent is None or isinstance(thread.parent, discord.ForumChannel):
        return
    # A thread a member starts on an old reply is their own doing: nothing should move out of it
    if not created_by_bot(thread):
        return
    message = thread.starter_message or await starter_message(thread)
    if message is None or not should_move(message):
        return
    await move_reply(message, thread)


def created_by_bot(thread):
    """Whether a bot made the thread, as one that auto-threads a channel does. That is where the reply it
    threads belongs: a member's own thread on that reply says nothing about auto-threading. An owner the
    cache doesn't know (a webhook's, say) counts as no bot's, so nothing moves."""
    owner = thread.owner
    return bool(owner and owner.bot)


async def starter_message(thread):
    """The message the thread was started from, from Discord when the cache hasn't got it."""
    try:
        return await thread.parent.fetch_message(thread.id)
    except discord.NotFound:
        return None
    except Exception as e:
        print(f"Couldn't look up the message thread {thread.id} was started from: {e!r}")
        return None


async def move_reply(message, thread):
    """Moves message out of its own thread and into the thread of the message it replies to, where it
    belongs."""
    # Nowhere to move it to: the message it replies to has no thread (posted before auto-threading was on,
    # or by a bot), so the reply stays in the channel
    target = await thread_of(message.guild, message.reference.message_id)
    if target is None or target.id == thread.id:
        return
    if thread.locked or target.locked:
        # Someone else's lock, such as a moderator's: their call stands, so the reply stays. A locked
        # target is also how a reply to a reply that is moving, or has moved, looks: that reply's thread is
        # locked for the move and closed after it, so this one stays rather than going into a dead thread
        return
    if not copyable(message):
        return
    try:
        await thread.edit(locked=True, reason=LOCK_REASON)
    except Exception as e:
        print(f"Couldn't lock thread {thread.id}, so its reply stays in the channel: {e!r}")
        return
    stayed = True
    try:
        view = KeepView(message.author.id)
        prompt = await thread.send(
            PROMPT.format(seconds=OPT_OUT_SECONDS, channel=message.channel.mention), view=view)
        await view.wait()
        if view.kept:
            await clear_prompt(prompt)
        else:
            outcome = await move(message, thread, target, prompt)
            # A reply deleted meanwhile has left the channel too, so its thread is closed all the same
            stayed = outcome is False
            if outcome:
                # Its thread stays locked behind it, so the prompt becomes a line saying where the reply
                # went, rather than leaving a button that looks pressable in a thread nobody can write in
                await edit_prompt(prompt, MOVED.format(thread=target.mention))
    finally:
        # A reply that stayed in the channel gets its thread back. One that moved leaves its thread closed:
        # locked, so nobody can write in a thread whose message has gone, and archived, so it drops out of
        # the channel's thread list instead of sitting there empty. Nothing about any of this is saved, so
        # a restart in the middle leaves the thread locked too.
        await (unlock if stayed else close_thread)(thread)


async def move(message, thread, target, prompt):
    """Posts the reply in target, then deletes it, and returns whether it moved: True if it did, False if
    it stays in the channel, and None if it was deleted meanwhile, so there was nothing to move. A failure
    leaves the reply in the channel and says why in prompt, which goes with its thread once the reply
    moves."""
    # The reply as it is now, after the opt-out: its author or a moderator may have deleted it, and its
    # author may have edited it
    try:
        message = await thread.parent.fetch_message(message.id)
    except discord.NotFound:
        await edit_prompt(prompt, GONE)
        return None
    except Exception as e:
        print(f"Couldn't look up reply {message.id} again before moving it: {e!r}")
        await edit_prompt(prompt, UNABLE.format(reason="I couldn't check it was still there"))
        return False
    # The target as it is now too: an archived thread came from Discord rather than the cache, and that copy
    # doesn't follow a lock put on it since
    target = await thread_of(message.guild, target.id)
    if target is None:
        await edit_prompt(prompt, UNABLE.format(reason="I couldn't find its thread"))
        return False
    if target.locked:
        # Locked while the reply waited, by a moderator or by another move: their call stands, and a locked
        # thread is never reopened
        await edit_prompt(prompt, UNABLE.format(reason="its thread is locked"))
        return False
    if not copyable(message):
        await edit_prompt(prompt, UNABLE.format(reason="it has something I can't copy"))
        return False
    try:
        files = await attachment_files(message)
    except Exception as e:
        print(f"Couldn't fetch the attachments of reply {message.id}: {e!r}")
        await edit_prompt(prompt, UNABLE.format(reason="I couldn't fetch its attachments"))
        return False
    notice = None
    copy = None
    try:
        if target.archived:
            await target.edit(archived=False, reason=UNARCHIVE_REASON)  # so it takes the copy
        notice = await notify(target, message)
        try:
            copy = await send_copy(target, message, files)
        except discord.NotFound:
            # The webhook it was posted with is gone, so another takes its place, and one more try
            _webhooks.pop(target.parent_id, None)
            copy = await send_copy(target, message, await attachment_files(message))
    except Exception as e:
        print(f"Error copying reply {message.id} into thread {target.id}: {e!r}")
        # Nothing moved, so nobody should be pinged about it
        await remove_notice(notice)
        await edit_prompt(prompt, UNABLE.format(reason="its thread didn't take the copy"))
        return False
    try:
        await message.delete()
    except discord.NotFound:
        # Deleted by its author or a moderator in the moment between the copy and this: what they took down
        # shouldn't live on as the copy, so it goes too, with the notice that announced it
        await remove_notice(copy)
        await remove_notice(notice)
        await edit_prompt(prompt, GONE)
        return None
    except Exception as e:
        print(f"Error deleting reply {message.id} after copying it into thread {target.id}: {e!r}")
        # It's in both places now, so its thread stays open to say so
        await edit_prompt(prompt, DUPLICATED.format(channel=message.channel.mention))
        return False
    return True


def copyable(message):
    """Whether a copy can carry everything in the reply. Stickers and polls can't be posted through a
    webhook, so a reply with either stays put rather than losing them."""
    return not message.stickers and getattr(message, "poll", None) is None


async def notify(target, message):
    """Pings, in target and just above the copy, the member whose reply moved and the thread's own author,
    whose reply would otherwise go unanswered in their thread. The author only hears of it if the reply
    pinged them: a reply that didn't stays quiet about it, as it would have in the channel."""
    users = [message.author]
    lines = []
    op = await thread_author(target)
    # A reply that pinged the message it replies to lists that message's author among its mentions
    if op is not None and any(u.id == op.id for u in message.mentions):
        users.append(op)
        lines.append(NEW_REPLY.format(op=op.mention))
    lines.append(MOVE_NOTICE.format(author=message.author.mention, channel=message.channel.mention))
    return await target.send("\n".join(lines), allowed_mentions=discord.AllowedMentions(users=users))


async def remove_notice(notice):
    """Takes a notice, or a copy, back down when the move it was part of didn't happen."""
    if notice is None:
        return
    try:
        await notice.delete()
    except Exception as e:
        print(f"Error deleting a notice for a reply that didn't move: {e!r}")


async def thread_author(thread):
    """The member who wrote the message the thread belongs to, or None if it can't be found."""
    starter = thread.starter_message or await starter_message(thread)
    return starter.author if starter is not None else None


async def send_copy(target, message, files):
    """Posts the reply in target as its author, whose name and picture the webhook takes: as close as
    Discord gets to moving the message itself. Returns the copy, so it can be taken down again."""
    webhook = await webhook_for(target)
    return await webhook.send(
        message.content, username=message.author.display_name,
        avatar_url=message.author.display_avatar.url, thread=target, files=files, wait=True,
        allowed_mentions=discord.AllowedMentions.none())


async def webhook_for(thread):
    """The webhook the bot posts copies with in the thread's channel: the one it made before, or a new one.
    A webhook can post in the channel's threads, and takes the author's name and picture per message."""
    webhook = _webhooks.get(thread.parent_id)
    if webhook is not None:
        return webhook
    lock = _webhook_locks.setdefault(thread.parent_id, asyncio.Lock())
    async with lock:
        # Another move in the same channel may have made it while this one waited
        webhook = _webhooks.get(thread.parent_id)
        if webhook is None:
            webhook = next((w for w in await thread.parent.webhooks() if w.name == WEBHOOK_NAME), None)
            if webhook is None:
                webhook = await thread.parent.create_webhook(name=WEBHOOK_NAME, reason=WEBHOOK_REASON)
            _webhooks[thread.parent_id] = webhook
    return webhook


async def attachment_files(message):
    """The reply's attachments, to post them again with the copy. One that can't be fetched raises, so
    the reply stays where it is rather than moving without it."""
    return [await attachment.to_file() for attachment in message.attachments]


async def thread_of(guild, message_id):
    """The thread a message started, if it has one: from the cache, or else from Discord, since archived
    threads usually aren't cached."""
    thread = guild.get_channel_or_thread(message_id)
    if thread is not None:
        return thread
    try:
        return await guild.fetch_channel(message_id)
    except discord.NotFound:
        return None
    except Exception as e:
        print(f"Couldn't look up thread {message_id}: {e!r}")
        return None


async def unlock(thread):
    """Lets the thread be written in again, or notes that it's gone with the message it belonged to."""
    try:
        await thread.edit(locked=False)
    except discord.NotFound:
        pass
    except Exception as e:
        print(f"Error unlocking thread {thread.id}, so it stays locked: {e!r}")


async def close_thread(thread):
    """Closes the thread once its reply has moved out of it: archived, so it falls out of the channel's
    thread list, and still locked from before the move, so nobody can write in a thread whose message has
    gone. Should Discord ever take such a thread down with its message, there's nothing left to close,
    which is no trouble."""
    try:
        await thread.edit(archived=True, reason=CLOSE_REASON)
    except discord.NotFound:
        pass
    except Exception as e:
        print(f"Error closing thread {thread.id} after moving its reply, so it stays locked: {e!r}")


async def edit_prompt(prompt, content):
    try:
        await prompt.edit(content=content, view=None)
    except Exception as e:
        print(f"Error updating the auto-threading prompt: {e!r}")


class KeepView(discord.ui.View):
    """The button that keeps the reply in the channel. Only its author can press it, and only until the
    view times out, after which the reply moves."""
    def __init__(self, author_id):
        super().__init__(timeout=OPT_OUT_SECONDS)
        self.author_id = author_id
        self.kept = False

    @discord.ui.button(label=KEEP_BUTTON, style=discord.ButtonStyle.secondary)
    async def keep(self, interaction, button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the person who posted the reply can keep it here.", ephemeral=True)
            return
        # True before answering, so a click that went through keeps the reply even if the answer fails
        self.kept = True
        self.stop()
        try:
            # Ephemeral, so it answers the author and leaves nothing behind for anyone else in the thread
            await interaction.response.send_message(KEPT, ephemeral=True)
        except Exception as e:
            print(f"Error confirming a kept reply: {e!r}")
        await clear_prompt(interaction.message)


async def clear_prompt(prompt):
    """Takes an answered prompt down: it asked whether to keep the reply, and that's settled. Only its
    author was ever meant to see it, and the answer went to them alone."""
    try:
        await prompt.delete()
    except Exception as e:
        print(f"Error deleting an answered auto-threading prompt: {e!r}")
