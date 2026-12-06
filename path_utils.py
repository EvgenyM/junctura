import os
import hashlib

from pathlib import Path

DATA_ROOT_PATH = os.getenv('DATA_ROOT_PATH')
SOURCES_SUBCATALOGUE = os.getenv('SOURCES_SUBCATALOGUE')
AUDIO_SUBCATALOGUE = os.getenv('AUDIO_SUBCATALOGUE')
TEXT_SUBCATALOGUE = os.getenv('TEXT_SUBCATALOGUE')
SUMMARIES_SUBCATALOGUE = os.getenv("SUMMARIES_SUBCATALOGUE")


def media_id(url: str) -> str:
    return hashlib.md5(url.encode('utf-8')).hexdigest()


def sources_result_subcatalogue() -> str:
    return os.path.join(os.path.expanduser(DATA_ROOT_PATH), SOURCES_SUBCATALOGUE)


# def sources_result_path(filename: str) -> str:
#     return os.path.join(sources_result_subcatalogue(), filename)


def source_file_path(media_id: str) -> Path:
    return next(Path(sources_result_subcatalogue()).glob(f"{media_id}.*"), None)


def source_file_exists(media_id: str) -> bool:
    return True if source_file_path(media_id) else False


def audio_result_subcatalogue() -> str:
    return os.path.join(os.path.expanduser(DATA_ROOT_PATH), AUDIO_SUBCATALOGUE)


def audio_file_path(audio_track_id: str) -> str:
    return os.path.join(audio_result_subcatalogue(), f"{audio_track_id}.mkv")


def diarized_result_subcatalogue() -> str:
    return os.path.join(os.path.expanduser(DATA_ROOT_PATH), TEXT_SUBCATALOGUE)


def diarized_result_path(audio_track_id: str) -> str:
    return os.path.join(diarized_result_subcatalogue(), f"{audio_track_id}.json")


def summarized_result_subcatalogue() -> str:
    return os.path.join(os.path.expanduser(DATA_ROOT_PATH), SUMMARIES_SUBCATALOGUE)


def summarized_result_path(record_id: str, model_name: str = "", context_size: int = 0,
                           summarizer_name: str = "") -> str:
    suffix = f"_{model_name.replace(':', '_').replace('/', '_')}" if model_name else ""
    suffix += f"_ctx{context_size}" if context_size else ""
    suffix += f"_{summarizer_name}" if summarizer_name else ""
    return os.path.join(summarized_result_subcatalogue(), f"{record_id}{suffix}.html")
