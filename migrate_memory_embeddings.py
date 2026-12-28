"""Достраивает только отсутствующие векторы в локальной базе памяти."""

import json

from memory.database import Database


def migrate(database: Database) -> int:
    connection = database.connection
    missing = connection.execute(
        "SELECT id, content FROM memories WHERE embedding IS NULL ORDER BY id"
    ).fetchall()
    updated = 0
    for memory_id, content in missing:
        # Пока отвечает Ollama, не блокируем запись из окна или консоли.
        embedding = database.embedding_provider.embed(content)
        with connection:
            updated += connection.execute(
                "UPDATE memories SET embedding=? WHERE id=? AND content=? AND embedding IS NULL",
                (json.dumps(embedding), memory_id, content),
            ).rowcount
    return updated


if __name__ == "__main__":
    database = Database()
    try:
        print(f"Обновлено воспоминаний: {migrate(database)}")
    finally:
        database.close()
