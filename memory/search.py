"""Поиск по нормированным векторам. SQLite остаётся источником данных."""

import json

from core.events import emit


class MemorySearch:
    def __init__(self, database):
        self.database = database
        self._version = None
        self._groups = {}

    def _refresh(self):
        db = self.database.connection
        # total_changes видит изменения через наше соединение, data_version —
        # записи из другого окна, консоли или скрипта миграции.
        version = (db.total_changes, db.execute("PRAGMA data_version").fetchone()[0])
        if version == self._version:
            return

        import numpy as np

        groups = {}
        skipped = 0
        for key, text, created, raw in db.execute(
            "SELECT id, content, created_at, embedding FROM memories "
            "WHERE embedding IS NOT NULL ORDER BY id"
        ):
            try:
                vector = np.asarray(json.loads(raw), dtype=np.float64)
                if vector.ndim != 1 or not vector.size or not np.isfinite(vector).all():
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                skipped += 1
                continue
            # Один вектор другой размерности не должен ломать весь поиск.
            rows, vectors = groups.setdefault(vector.size, ([], []))
            rows.append((key, text, created))
            vectors.append(vector)

        if skipped:
            emit("memory", f"Пропущено повреждённых векторов: {skipped}", level="warning")
        if len(groups) > 1:
            emit("memory", "В базе разные размеры векторов. Сравниваю только совместимые.", level="warning")
        index = {}
        for size, (rows, vectors) in groups.items():
            matrix = np.stack(vectors)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            np.divide(matrix, norms, out=matrix, where=norms != 0)
            index[size] = (rows, matrix)
        self._groups, self._version = index, version

    def search(self, query: str, limit: int = 3, *, embedding=None):
        if limit <= 0:
            return []
        self._refresh()
        if not self._groups:
            return []

        import numpy as np

        if embedding is None:
            embedding = self.database.embedding_provider.embed(query)
        vector = np.asarray(embedding, dtype=np.float64)
        if vector.ndim != 1 or vector.size not in self._groups or not np.isfinite(vector).all():
            raise ValueError("Вектор запроса не соответствует модели эмбеддингов базы памяти.")
        rows, matrix = self._groups[vector.size]
        norm = np.linalg.norm(vector)
        if norm:
            vector = vector / norm
        scores = np.einsum("ij,j->i", matrix, vector)
        best = np.argsort(-scores, kind="stable")[:limit]
        return [(*rows[i], float(scores[i])) for i in best]
