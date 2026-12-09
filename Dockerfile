FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY guard ./guard
COPY policies ./policies
RUN pip install --no-cache-dir .
RUN mkdir /data && chown 1000:1000 /data
ENV GUARD_DB_PATH=/data/guard.db
VOLUME /data
EXPOSE 8080
USER 1000
CMD ["uvicorn", "guard.app:build", "--factory", "--host", "0.0.0.0", "--port", "8080"]
