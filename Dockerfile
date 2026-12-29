FROM python:3.12-alpine
RUN pip install --no-cache-dir "discord.py==2.7.1"
WORKDIR /app
ENV PYTHONUNBUFFERED=1
# bot.py is bind-mounted at /app/bot.py by the compose file; uncomment the next
# two lines only if you'd rather bake the code into the image (requires rebuild
# on every code change).
# COPY bot.py /app/bot.py
CMD ["python3", "-u", "/app/bot.py"]
