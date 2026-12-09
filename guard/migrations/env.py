from alembic import context

config = context.config
connection = config.attributes.get("connection")
if connection is None:  # `alembic -c alembic.ini upgrade head` from the command line
    from sqlalchemy import create_engine
    from guard.store import resolve_url
    import os
    connection = create_engine(resolve_url(os.environ.get("GUARD_DATABASE_URL") or os.environ.get("GUARD_DB_PATH", "guard.db"))).connect()

context.configure(connection=connection, target_metadata=None, render_as_batch=connection.dialect.name == "sqlite")
with context.begin_transaction():
    context.run_migrations()
if config.attributes.get("connection") is None:
    connection.commit()
