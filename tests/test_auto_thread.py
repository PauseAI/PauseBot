"""Moving replies into the thread of the message they reply to, in a channel that auto-threads."""
import asyncio
import types

import discord
import pytest

import auto_thread

CHANNEL = 111  # the channel a thread belongs to
ELSEWHERE = 222
AUTHOR = 333
SOMEONE_ELSE = 444
OP = 888  # who wrote the message each thread belongs to
REPLY = 5555
TARGET = 6666


def not_found():
    return discord.NotFound(types.SimpleNamespace(status=404, reason="Not Found"), "gone")


def http_error():
    return discord.HTTPException(types.SimpleNamespace(status=500, reason="oops"), "oops")


async def refuse(name=None, reason=None):
    """A channel that won't take a webhook."""
    raise http_error()


class FakeAttachment:
    def __init__(self, filename="photo.png"):
        self.filename = filename

    async def to_file(self):
        return f"file:{self.filename}"


class FakePost:
    """A message the bot posted in a thread."""

    def __init__(self, content, files, view, locked, allowed_mentions=None):
        self.content, self.files, self.view = content, files, view
        self.locked_when_sent = locked
        self.allowed_mentions = allowed_mentions
        self.edits = []    # (content, view)
        self.deleted = []  # set when the bot takes it back down

    async def edit(self, content=None, view=None):
        self.edits.append((content, view))

    async def delete(self):
        self.deleted.append(True)


class FakeWebhook:
    """The webhook a moved reply goes up through."""

    def __init__(self, name=auto_thread.WEBHOOK_NAME):
        self.name = name
        self.sent = []     # the keyword arguments of every send
        self.gone = False  # a webhook deleted in Discord's UI

    async def send(self, content=None, **kwargs):
        if self.gone:
            raise not_found()
        self.sent.append({"content": content, **kwargs})


class FakeChannel:
    """The channel a thread belongs to, where the webhook lives."""

    def __init__(self, channel_id=CHANNEL, webhooks=()):
        self.id = channel_id
        self.existing = list(webhooks)
        self.created = []   # the webhooks made here
        self.messages = {}  # what fetch_message can still find
        self.fetched = []

    async def webhooks(self):
        return [w for w in self.existing if not w.gone]

    async def create_webhook(self, name=None, reason=None):
        webhook = FakeWebhook(name)
        self.existing.append(webhook)
        self.created.append(webhook)
        return webhook

    async def fetch_message(self, message_id):
        self.fetched.append(message_id)
        if message_id not in self.messages:
            raise not_found()
        return self.messages[message_id]


class FakeForumChannel(discord.ForumChannel):
    """A forum, where every post is a thread from the start."""

    def __init__(self):
        self.id = CHANNEL


class FakeThread:
    def __init__(self, thread_id, channel=None, archived=False, locked=False, starter=None,
                 owner_bot=True):
        self.id = thread_id
        self.parent = channel or FakeChannel()
        self.parent_id = self.parent.id
        self.locked = locked
        self.archived = archived
        self.starter_message = starter  # the cache's copy of the message it was started from
        # In Discord the owner is whoever started the thread, which for auto-threading is a bot
        self.owner = types.SimpleNamespace(bot=owner_bot)
        self.locks = []  # every locked flag set here, in order
        self.sent = []   # the posts the bot sent here
        self.deleted = False  # a thread goes with the message it was started from
        self.fail_send = None

    async def edit(self, locked=None, archived=None, reason=None):
        if self.deleted:
            raise not_found()
        if archived is not None:
            self.archived = archived
        if locked is not None:
            self.locked = locked
            self.locks.append(locked)

    async def send(self, content=None, files=None, allowed_mentions=None, view=None):
        if self.deleted:
            raise not_found()
        if self.fail_send:
            raise self.fail_send
        post = FakePost(content, files, view, self.locked, allowed_mentions)
        self.sent.append(post)
        return post


class FakeGuild:
    """The server: what its thread cache holds, and what Discord answers for outside it."""

    def __init__(self, threads=()):
        self.cache = {t.id: t for t in threads}
        self.fetchable = dict(self.cache)
        self.fetched = []

    def get_channel_or_thread(self, channel_id):
        return self.cache.get(channel_id)

    async def fetch_channel(self, channel_id):
        self.fetched.append(channel_id)
        if channel_id not in self.fetchable:
            raise not_found()
        return self.fetchable[channel_id]


class FakeMessage:
    def __init__(self, message_id=REPLY, channel=CHANNEL, author=AUTHOR, content="hello",
                 reply_to=TARGET, bot=False, attachments=(), mentions=(), mentions_op=False):
        self.id = message_id
        self.content = content
        self.author = types.SimpleNamespace(
            id=author, bot=bot, mention=f"<@{author}>", display_name="Ada",
            display_avatar=types.SimpleNamespace(url="https://cdn.example/ada.png"))
        self.channel = types.SimpleNamespace(id=channel, mention=f"<#{channel}>")
        self.reference = (None if reply_to is None
                          else types.SimpleNamespace(message_id=reply_to, channel_id=channel))
        self.attachments = list(attachments)
        self.mentions = list(mentions) + ([types.SimpleNamespace(id=OP)] if mentions_op else [])
        self.thread = None  # the thread made for it, which goes when it does
        self.deleted = []
        self.fail_delete = None

    async def delete(self):
        if self.fail_delete:
            raise self.fail_delete
        self.deleted.append(self.id)
        if self.thread:
            self.thread.deleted = True


def setup(message=None, threads=None, channel=None):
    """The reply in the thread just made for it, with the guild and the threads around it: a
    channel's threads all belong to it, as they do in Discord."""
    message = message or FakeMessage()
    channel = channel or FakeChannel(message.channel.id)
    guild = FakeGuild(threads or [])
    message.guild = guild
    for thread in guild.cache.values():
        thread.parent, thread.parent_id = channel, channel.id
        if thread.starter_message is None:
            thread.starter_message = FakeMessage(message_id=thread.id, author=OP, content="original",
                                                 reply_to=None)
    thread = FakeThread(REPLY, channel=channel, starter=message)
    message.thread = thread
    guild.cache[thread.id] = thread
    return message, thread, guild


class FakeView:
    """Stands in for the opt-out button: wait ends when the test says so, and kept is the test's call."""

    def __init__(self, author_id):
        self.author_id = author_id
        self.kept = False
        self.release = None  # set by the test to let the wait finish

    async def wait(self):
        await self.release.wait()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    """Opting out or not takes the test's own time, and nothing is kept between tests."""
    monkeypatch.setattr(auto_thread, "OPT_OUT_SECONDS", 0.01)
    monkeypatch.setattr(auto_thread, "_webhooks", {})
    monkeypatch.setattr(auto_thread, "_webhook_locks", {})


@pytest.fixture
def opt_out(monkeypatch):
    """The opt-out view made for the reply, ending at once unless the test sets hold before the move."""
    class OptOut:
        def __init__(self, monkeypatch):
            self.made = []
            self.hold = False
            monkeypatch.setattr(auto_thread, "KeepView", self.make)

        def make(self, author_id):
            view = FakeView(author_id)
            view.release = asyncio.Event()
            if not self.hold:
                view.release.set()
            self.made.append(view)
            return view

    return OptOut(monkeypatch)


def click(user_id):
    """An interaction with the opt-out button."""
    class Response:
        def __init__(self):
            self.edits, self.messages = [], []

        async def edit_message(self, content=None, view=None):
            self.edits.append((content, view))

        async def send_message(self, content, ephemeral=False):
            self.messages.append((content, ephemeral))

    return types.SimpleNamespace(user=types.SimpleNamespace(id=user_id), response=Response())


# Ã¢â€â‚¬Ã¢â€â‚¬ Moving Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

async def test_a_reply_is_moved_into_the_thread_of_the_message_it_replies_to(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, guild = setup(threads=[target_thread])
    await auto_thread.handle_new_thread(thread)
    [copy] = target_thread.parent.created[0].sent
    assert copy["content"] == "hello"
    assert copy["thread"] is target_thread
    assert message.deleted == [REPLY]
    # The prompt and its button came first, and the thread went with the reply, so it isn't unlocked
    assert thread.sent[0].view is opt_out.made[0]
    assert thread.locks == [True]


async def test_the_copy_goes_up_as_the_member_with_their_picture(opt_out):
    message, thread, _ = setup(threads=[FakeThread(TARGET)])
    await auto_thread.handle_new_thread(thread)
    [copy] = thread.parent.created[0].sent
    assert copy["username"] == "Ada"
    assert copy["avatar_url"] == "https://cdn.example/ada.png"


async def test_the_copy_keeps_the_attachments_and_never_pings(opt_out):
    message, thread, _ = setup(FakeMessage(attachments=[FakeAttachment(), FakeAttachment("x.png")]),
                               threads=[FakeThread(TARGET)])
    await auto_thread.handle_new_thread(thread)
    [copy] = thread.parent.created[0].sent
    assert copy["files"] == ["file:photo.png", "file:x.png"]
    assert (copy["allowed_mentions"].everyone, copy["allowed_mentions"].users) == (False, False)


async def test_the_replys_thread_is_locked_while_its_author_can_opt_out(opt_out):
    message, thread, _ = setup(threads=[FakeThread(TARGET)])
    await auto_thread.handle_new_thread(thread)
    assert thread.sent[0].locked_when_sent is True


async def test_the_author_can_keep_the_reply_in_the_channel(opt_out):
    message, thread, _ = setup(threads=[FakeThread(TARGET)])
    opt_out.hold = True  # the author has yet to decide

    async def keep():
        while not thread.sent:
            await asyncio.sleep(0.001)
        opt_out.made[0].kept = True
        opt_out.made[0].release.set()

    keeping = asyncio.create_task(keep())
    await auto_thread.handle_new_thread(thread)
    await keeping
    assert message.deleted == []
    assert thread.parent.created == []  # no copy made
    # Locked for the opt-out, then let be again
    assert thread.locks == [True, False]


async def test_the_message_comes_from_discord_when_the_cache_hasnt_got_it(opt_out):
    message, thread, _ = setup(threads=[FakeThread(TARGET)])
    thread.starter_message = None
    thread.parent.messages[REPLY] = message
    await auto_thread.handle_new_thread(thread)
    assert thread.parent.fetched == [REPLY]
    assert message.deleted == [REPLY]


async def test_a_thread_on_a_message_that_isnt_a_reply_is_left_alone(opt_out):
    message, thread, _ = setup(FakeMessage(reply_to=None), threads=[FakeThread(TARGET)])
    await auto_thread.handle_new_thread(thread)
    assert thread.locks == [] and thread.parent.created == [] and message.deleted == []


async def test_a_thread_on_a_bots_message_is_left_alone(opt_out):
    message, thread, _ = setup(FakeMessage(bot=True), threads=[FakeThread(TARGET)])
    await auto_thread.handle_new_thread(thread)
    assert thread.locks == [] and message.deleted == []


async def test_a_thread_on_a_message_forwarded_from_another_channel_is_left_alone(opt_out):
    message, thread, _ = setup(threads=[FakeThread(TARGET)])
    message.reference.channel_id = ELSEWHERE
    await auto_thread.handle_new_thread(thread)
    assert thread.locks == [] and message.deleted == []


async def test_a_thread_a_member_started_on_an_old_reply_is_left_alone(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(threads=[target_thread])
    thread.owner = types.SimpleNamespace(bot=False)  # a member's own thread, not an auto-threading bot's
    await auto_thread.handle_new_thread(thread)
    assert thread.locks == [] and target_thread.parent.created == [] and message.deleted == []


async def test_a_forum_post_is_left_alone(opt_out):
    message, thread, _ = setup(FakeMessage(), threads=[FakeThread(TARGET)], channel=FakeForumChannel())
    await auto_thread.handle_new_thread(thread)
    assert thread.locks == [] and message.deleted == []


async def test_a_message_without_a_thread_to_move_into_is_left_alone(opt_out):
    message, thread, _ = setup()  # the message it replies to has no thread
    await auto_thread.handle_new_thread(thread)
    assert thread.locks == [] and thread.sent == [] and message.deleted == []


async def test_a_reply_stays_when_a_moderator_locked_its_thread(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(threads=[target_thread])
    thread.locked = True
    await auto_thread.handle_new_thread(thread)
    assert thread.locks == [] and target_thread.parent.created == [] and message.deleted == []


async def test_the_copy_reopens_the_thread_it_goes_in(opt_out):
    message, thread, _ = setup(threads=[FakeThread(TARGET, archived=True)])
    await auto_thread.handle_new_thread(thread)
    target = message.guild.cache[TARGET]
    assert target.archived is False
    assert len(target.parent.created[0].sent) == 1


async def test_an_archived_thread_is_looked_up_when_the_cache_hasnt_got_it(opt_out):
    message, thread, guild = setup()
    guild.fetchable[TARGET] = FakeThread(TARGET)
    await auto_thread.handle_new_thread(thread)
    assert guild.fetched == [TARGET]
    assert message.deleted == [REPLY]


# Ã¢â€â‚¬Ã¢â€â‚¬ Pinging about the move Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

async def test_the_notice_pings_the_author_just_above_the_copy(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(threads=[target_thread])
    await auto_thread.handle_new_thread(thread)
    [notice] = target_thread.sent
    assert notice.content == auto_thread.MOVE_NOTICE.format(author=f"<@{AUTHOR}>", channel=f"<#{CHANNEL}>")
    assert [u.id for u in notice.allowed_mentions.users] == [AUTHOR]
    assert len(target_thread.parent.created[0].sent) == 1  # the copy, right after it


async def test_the_notice_pings_the_threads_author_when_the_reply_did(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(FakeMessage(mentions_op=True), threads=[target_thread])
    await auto_thread.handle_new_thread(thread)
    [notice] = target_thread.sent
    assert notice.content == (auto_thread.NEW_REPLY.format(op=f"<@{OP}>") + "\n"
                              + auto_thread.MOVE_NOTICE.format(author=f"<@{AUTHOR}>", channel=f"<#{CHANNEL}>"))
    assert [u.id for u in notice.allowed_mentions.users] == [AUTHOR, OP]


async def test_the_notice_leaves_the_threads_author_alone_when_the_reply_didnt_ping_them(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(FakeMessage(mentions=[types.SimpleNamespace(id=SOMEONE_ELSE)]),
                               threads=[target_thread])
    await auto_thread.handle_new_thread(thread)
    [notice] = target_thread.sent
    assert f"<@{OP}>" not in notice.content


async def test_the_notice_is_taken_down_when_the_copy_fails(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(threads=[target_thread])
    thread.parent.create_webhook = refuse
    await auto_thread.handle_new_thread(thread)
    [notice] = target_thread.sent
    assert notice.deleted == [True]


# Ã¢â€â‚¬Ã¢â€â‚¬ The webhook Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬
async def test_the_webhook_is_made_once_for_a_channel(opt_out):
    channel = FakeChannel()
    target_thread = FakeThread(TARGET, channel=channel)
    message, thread, _ = setup(threads=[target_thread], channel=channel)
    await auto_thread.handle_new_thread(thread)
    other, other_thread, _ = setup(FakeMessage(message_id=7777), threads=[target_thread], channel=channel)
    await auto_thread.handle_new_thread(other_thread)
    assert len(channel.created) == 1
    assert len(channel.created[0].sent) == 2


async def test_a_webhook_it_made_before_is_used_again(opt_out):
    existing = FakeWebhook()
    channel = FakeChannel(webhooks=[existing])
    message, thread, _ = setup(threads=[FakeThread(TARGET, channel=channel)], channel=channel)
    await auto_thread.handle_new_thread(thread)
    assert channel.created == []
    assert len(existing.sent) == 1


async def test_a_deleted_webhook_is_replaced_for_the_copy(opt_out):
    gone = FakeWebhook()
    gone.gone = True
    channel = FakeChannel(webhooks=[gone])
    message, thread, _ = setup(threads=[FakeThread(TARGET, channel=channel)], channel=channel)
    await auto_thread.handle_new_thread(thread)
    assert len(channel.created) == 1
    assert len(channel.created[0].sent) == 1
    assert message.deleted == [REPLY]


# Ã¢â€â‚¬Ã¢â€â‚¬ Failing to move Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

async def test_a_reply_stays_and_its_thread_is_unlocked_when_the_prompt_fails(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(threads=[target_thread])
    thread.fail_send = http_error()
    await auto_thread.handle_new_thread_safely(thread)
    assert message.deleted == [] and target_thread.parent.created == []
    assert thread.locks == [True, False]


async def test_a_reply_stays_and_says_so_when_its_thread_doesnt_take_the_copy(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(threads=[target_thread])
    thread.parent.create_webhook = refuse
    await auto_thread.handle_new_thread(thread)
    assert message.deleted == []
    [prompt] = thread.sent
    assert prompt.edits[0][0] == auto_thread.UNABLE.format(reason="its thread didn't take the copy")
    assert thread.locks == [True, False]


async def test_a_reply_deleted_meanwhile_is_no_trouble(opt_out):
    target_thread = FakeThread(TARGET)
    message, thread, _ = setup(threads=[target_thread])
    message.fail_delete = not_found()
    await auto_thread.handle_new_thread(thread)
    assert target_thread.parent.created[0].sent != []
    # Still there as far as the fake knows, so it's unlocked and its prompt left as it was
    assert thread.locks == [True, False]
    assert thread.sent[0].edits == []


async def test_a_reply_that_cant_be_deleted_says_it_is_in_both_places(opt_out):
    message, thread, _ = setup(threads=[FakeThread(TARGET)])
    message.fail_delete = http_error()
    await auto_thread.handle_new_thread(thread)
    [prompt] = thread.sent
    assert prompt.edits[0][0] == auto_thread.DUPLICATED.format(channel=f"<#{CHANNEL}>")


async def test_a_thread_deleted_meanwhile_is_no_trouble_to_unlock(opt_out):
    thread = FakeThread(REPLY)
    thread.deleted = True
    await auto_thread.unlock(thread)  # no error, as it went with the reply


# Ã¢â€â‚¬Ã¢â€â‚¬ The opt-out button Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬Ã¢â€â‚¬

async def test_only_the_author_can_keep_the_reply_here(monkeypatch):
    monkeypatch.setattr(auto_thread, "OPT_OUT_SECONDS", 10)
    view = auto_thread.KeepView(AUTHOR)
    stranger = click(SOMEONE_ELSE)
    await view.keep.callback(stranger)
    assert view.kept is False and not view.is_finished()
    assert stranger.response.messages == [("Only the person who posted the reply can keep it here.", True)]


async def test_the_author_keeping_the_reply_says_so_and_stops_the_view(monkeypatch):
    monkeypatch.setattr(auto_thread, "OPT_OUT_SECONDS", 10)
    view = auto_thread.KeepView(AUTHOR)
    author = click(AUTHOR)
    await view.keep.callback(author)
    assert view.kept is True and view.is_finished()
    assert author.response.edits == [(auto_thread.KEPT, None)]
    assert view.timeout == 10
