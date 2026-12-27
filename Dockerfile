# Production runs this image (the README's "Railway services" section), and so does the
# standby on Render. audioop-lts needs Python 3.13 or later.
FROM python:3.13.18-slim-trixie

# Log lines appear as they're printed, not when Python's output buffer fills
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# The bot writes nothing to disk, so it needs no access to /app beyond reading it
RUN useradd --system --no-create-home pausebot
USER pausebot

ENV PORT=8080
EXPOSE 8080

# Exec form: a shell in front would keep SIGTERM from reaching the bot
CMD ["python", "main.py"]
