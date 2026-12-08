from __future__ import annotations

import gc
import json
import logging
import math
import struct
import threading
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from app.database import db
from app.scanner import get_short_path


logger = logging.getLogger("openvault.ai")
_ai_stop_events: dict[int, threading.Event] = {}


def request_ai_stop(job_id: int) -> bool:
    ev = _ai_stop_events.get(job_id)
    if ev:
        ev.set()
        return True
    return False


def _release_memory() -> None:
    gc.collect()
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def _pack_vector(vec: list[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def _unpack_vector(blob: bytes) -> list[float]:
    count = len(blob) // 4
    return list(struct.unpack(f"{count}f", blob))


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _run_stage1_embeddings_and_ocr(job_id: int, stop_event: threading.Event) -> None:
    items = db.fetch_all(
        """
        SELECT m.id, m.path, m.media_type
        FROM media_items m
        LEFT JOIN ai_embeddings e ON e.item_id = m.id
        WHERE m.media_type IN ('photo', 'live_photo')
          AND m.is_trashed = 0
          AND e.item_id IS NULL
        """
    )
    if not items:
        return

    db.execute(
        "UPDATE jobs SET message='Stage 1: Loading semantic embedding model...', total=?, progress=0, updated_at=datetime('now') WHERE id=?",
        (len(items), job_id),
    )

    try:
        import open_clip  # type: ignore
        import torch  # type: ignore

        device = "cuda" if torch.cuda.is_available() else "cpu"
        model, _, preprocess = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k", device=device)
        model.eval()
        batch: list[tuple[int, bytes]] = []

        for idx, item in enumerate(items, start=1):
            if stop_event.is_set():
                break
            try:
                with Image.open(get_short_path(Path(item["path"]))) as img:
                    tensor = preprocess(ImageOps.exif_transpose(img).convert("RGB")).unsqueeze(0).to(device)
                with torch.no_grad():
                    feat = model.encode_image(tensor)
                    feat = feat / feat.norm(dim=-1, keepdim=True)
                    vec = feat.squeeze(0).cpu().tolist()
                batch.append((item["id"], _pack_vector(vec)))
            except Exception as exc:
                logger.debug("Embedding failed for %s: %s", item["id"], exc)

            if len(batch) >= 20:
                db.executemany(
                    "INSERT OR REPLACE INTO ai_embeddings (item_id, model_name, vector_blob) VALUES (?, 'ViT-B-32', ?)",
                    batch,
                )
                batch.clear()
                db.execute("UPDATE jobs SET progress=?, updated_at=datetime('now') WHERE id=?", (idx, job_id))

        if batch:
            db.executemany(
                "INSERT OR REPLACE INTO ai_embeddings (item_id, model_name, vector_blob) VALUES (?, 'ViT-B-32', ?)",
                batch,
            )
        del model
    except ImportError:
        logger.info("open_clip/torch not installed; skipping Stage 1 semantic embeddings.")
    finally:
        _release_memory()

    # Optional OCR pass (sequential after embedding model is freed)
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        ocr = RapidOCR()
        ocr_items = db.fetch_all(
            "SELECT id, path FROM media_items WHERE media_type IN ('photo', 'live_photo') AND ocr_text IS NULL AND is_trashed = 0 LIMIT 500"
        )
        for item in ocr_items:
            if stop_event.is_set():
                break
            try:
                res, _ = ocr(get_short_path(Path(item["path"])))
                if res:
                    text = " ".join(line[1] for line in res if len(line) > 1).strip()
                    if text:
                        db.execute("UPDATE media_items SET ocr_text = ? WHERE id = ?", (text[:8000], item["id"]))
            except Exception:
                pass
        del ocr
    except ImportError:
        logger.info("rapidocr_onnxruntime not installed; skipping OCR.")
    finally:
        _release_memory()


def _run_stage2_safety(job_id: int, stop_event: threading.Event) -> None:
    items = db.fetch_all(
        """
        SELECT m.id, e.vector_blob
        FROM media_items m
        JOIN ai_embeddings e ON e.item_id = m.id
        WHERE m.safety_score IS NULL AND m.is_trashed = 0
        """
    )
    if not items:
        return

    db.execute(
        "UPDATE jobs SET message='Stage 2: Safety scoring...', total=?, progress=0, updated_at=datetime('now') WHERE id=?",
        (len(items), job_id),
    )

    try:
        import open_clip  # type: ignore
        import torch  # type: ignore

        device = "cuda" if torch.cuda.is_available() else "cpu"
        model, _, _ = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k", device=device)
        tokenizer = open_clip.get_tokenizer("ViT-B-32")
        prompts = tokenizer(["a safe everyday photo", "explicit nudity or nsfw content"]).to(device)
        with torch.no_grad():
            txt_feat = model.encode_text(prompts)
            txt_feat = txt_feat / txt_feat.norm(dim=-1, keepdim=True)
        safe_vec = txt_feat[0].cpu().tolist()
        nsfw_vec = txt_feat[1].cpu().tolist()
        del model

        for idx, item in enumerate(items, start=1):
            if stop_event.is_set():
                break
            vec = _unpack_vector(item["vector_blob"])
            s_safe = _cosine_similarity(vec, safe_vec)
            s_nsfw = _cosine_similarity(vec, nsfw_vec)
            score = max(0.0, min(1.0, 0.5 + (s_nsfw - s_safe) * 2.5))
            status = "safe"
            is_vaulted = 0
            if score >= 0.85:
                status = "hidden"
                is_vaulted = 1
            elif score >= 0.60:
                status = "quarantine"
            db.execute(
                "UPDATE media_items SET safety_score = ?, safety_status = ?, is_vaulted = MAX(is_vaulted, ?) WHERE id = ?",
                (round(score, 4), status, is_vaulted, item["id"]),
            )
            if idx % 25 == 0:
                db.execute("UPDATE jobs SET progress=?, updated_at=datetime('now') WHERE id=?", (idx, job_id))
    except ImportError:
        logger.info("open_clip/torch not installed; skipping Stage 2 safety scoring.")
    finally:
        _release_memory()


def _run_stage3_faces(job_id: int, stop_event: threading.Event) -> None:
    items = db.fetch_all(
        """
        SELECT m.id, m.path
        FROM media_items m
        LEFT JOIN faces f ON f.item_id = m.id
        WHERE m.media_type IN ('photo', 'live_photo') AND m.is_trashed = 0 AND f.id IS NULL
        """
    )
    if not items:
        return

    db.execute(
        "UPDATE jobs SET message='Stage 3: Face detection & clustering...', total=?, progress=0, updated_at=datetime('now') WHERE id=?",
        (len(items), job_id),
    )

    try:
        import cv2  # type: ignore
        from insightface.app import FaceAnalysis  # type: ignore

        app = FaceAnalysis(name="buffalo_l", providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        app.prepare(ctx_id=0, det_size=(640, 640))

        existing_clusters = db.fetch_all(
            """
            SELECT f.cluster_id, f.embedding_blob
            FROM faces f
            WHERE f.cluster_id IS NOT NULL
            GROUP BY f.cluster_id
            """
        )
        cluster_centroids: list[tuple[int, list[float]]] = [
            (c["cluster_id"], _unpack_vector(c["embedding_blob"])) for c in existing_clusters
        ]

        for idx, item in enumerate(items, start=1):
            if stop_event.is_set():
                break
            img = cv2.imread(get_short_path(Path(item["path"])))
            if img is None:
                continue
            detected = app.get(img)
            for face in detected:
                emb = face.normed_embedding.tolist()
                bbox = [int(v) for v in face.bbox.tolist()]
                conf = float(face.det_score)

                matched_cluster: int | None = None
                best_sim = 0.0
                for cid, centroid in cluster_centroids:
                    sim = _cosine_similarity(emb, centroid)
                    if sim > 0.55 and sim > best_sim:
                        best_sim = sim
                        matched_cluster = cid

                if matched_cluster is None:
                    matched_cluster = db.execute("INSERT INTO face_clusters (name) VALUES (NULL)")
                    cluster_centroids.append((matched_cluster, emb))

                db.execute(
                    "INSERT INTO faces (item_id, cluster_id, bbox_json, embedding_blob, confidence) VALUES (?, ?, ?, ?, ?)",
                    (item["id"], matched_cluster, json.dumps(bbox), _pack_vector(emb), conf),
                )

            if idx % 10 == 0:
                db.execute("UPDATE jobs SET progress=?, updated_at=datetime('now') WHERE id=?", (idx, job_id))

        del app
    except ImportError:
        logger.info("insightface/cv2 not installed; skipping Stage 3 face clustering.")
    finally:
        _release_memory()


def run_ai_pipeline(job_id: int, stages: list[int] | None = None) -> None:
    stop_event = threading.Event()
    _ai_stop_events[job_id] = stop_event
    selected = stages or [1, 2, 3]

    try:
        db.execute("UPDATE jobs SET status='running', updated_at=datetime('now') WHERE id=?", (job_id,))
        if 1 in selected and not stop_event.is_set():
            _run_stage1_embeddings_and_ocr(job_id, stop_event)
        if 2 in selected and not stop_event.is_set():
            _run_stage2_safety(job_id, stop_event)
        if 3 in selected and not stop_event.is_set():
            _run_stage3_faces(job_id, stop_event)

        if stop_event.is_set():
            db.execute("UPDATE jobs SET status='cancelled', message='AI pipeline stopped', updated_at=datetime('now') WHERE id=?", (job_id,))
        else:
            db.execute("UPDATE jobs SET status='completed', message='AI pipeline finished', updated_at=datetime('now') WHERE id=?", (job_id,))
    except Exception as exc:
        logger.exception("AI pipeline failed")
        db.execute("UPDATE jobs SET status='failed', message=?, updated_at=datetime('now') WHERE id=?", (str(exc), job_id))
    finally:
        _ai_stop_events.pop(job_id, None)
        _release_memory()


def semantic_search(query: str, limit: int = 50) -> list[dict[str, Any]]:
    q = query.strip()
    if not q:
        return []

    results: dict[int, tuple[float, dict[str, Any]]] = {}

    try:
        import open_clip  # type: ignore
        import torch  # type: ignore

        device = "cuda" if torch.cuda.is_available() else "cpu"
        model, _, _ = open_clip.create_model_and_transforms("ViT-B-32", pretrained="laion2b_s34b_b79k", device=device)
        tokenizer = open_clip.get_tokenizer("ViT-B-32")
        with torch.no_grad():
            txt = model.encode_text(tokenizer([q]).to(device))
            txt = txt / txt.norm(dim=-1, keepdim=True)
            q_vec = txt.squeeze(0).cpu().tolist()
        del model
        _release_memory()

        rows = db.fetch_all(
            """
            SELECT m.id, m.filename, m.media_type, m.taken_at, m.ocr_text, e.vector_blob
            FROM media_items m
            JOIN ai_embeddings e ON e.item_id = m.id
            WHERE m.is_vaulted = 0 AND m.is_trashed = 0
            """
        )
        for row in rows:
            sim = _cosine_similarity(q_vec, _unpack_vector(row["vector_blob"]))
            if sim >= 0.21:
                results[row["id"]] = (sim, {
                    "id": row["id"],
                    "filename": row["filename"],
                    "media_type": row["media_type"],
                    "taken_at": row["taken_at"],
                    "score": round(sim, 4),
                })
    except ImportError:
        pass

    like = f"%{q}%"
    meta_rows = db.fetch_all(
        """
        SELECT id, filename, media_type, taken_at
        FROM media_items
        WHERE is_vaulted = 0 AND is_trashed = 0
          AND (filename LIKE ? OR title LIKE ? OR ocr_text LIKE ? OR caption LIKE ?)
        LIMIT ?
        """,
        (like, like, like, like, limit),
    )
    for row in meta_rows:
        if row["id"] not in results:
            results[row["id"]] = (0.5, {**row, "score": 0.5})

    sorted_items = sorted(results.values(), key=lambda x: x[0], reverse=True)
    return [item for _, item in sorted_items[:limit]]