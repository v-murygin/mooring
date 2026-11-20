FROM python:3.13-slim
WORKDIR /app

# No requirements.txt and no pip install line: telegram is stdlib-only by
# construction, and an image with no database driver in it is what makes an
# accidental database import fail here rather than in production.
# telegram/tests/test_isolation.py is the check that runs before the deploy.
COPY telegram/wm_telegram wm_telegram

RUN adduser --disabled-password --gecos "" appuser \
    && chown -R appuser /app
USER appuser

# No EXPOSE: this container listens on nothing. It makes outbound calls only -
# to api.telegram.org, to core and to the panel on the Coolify network.
CMD ["python", "-m", "wm_telegram.main"]
