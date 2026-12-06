from unittest.mock import patch

import path_utils
from content_id import compute_content_id


def test_media_id_matches_compute_content_id():
    """media_id is a duplicate of compute_content_id; pin behaviour
    so the duplicate is safe to clean up later."""
    url = "https://example.com/foo"
    assert path_utils.media_id(url) == compute_content_id(url)


def test_summarized_result_path_with_no_metadata():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "SUMMARIES_SUBCATALOGUE", "summaries"):
        assert path_utils.summarized_result_path("xyz") == \
            "/tmp/cm/summaries/xyz.html"


def test_summarized_result_path_sanitises_colons_and_slashes_in_model_name():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "SUMMARIES_SUBCATALOGUE", "summaries"):
        assert path_utils.summarized_result_path("xyz", model_name="qwen2.5:9b") == \
            "/tmp/cm/summaries/xyz_qwen2.5_9b.html"
        assert path_utils.summarized_result_path("xyz", model_name="ollama/llama3") == \
            "/tmp/cm/summaries/xyz_ollama_llama3.html"


def test_summarized_result_path_includes_context_and_summarizer_name():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "SUMMARIES_SUBCATALOGUE", "summaries"):
        assert path_utils.summarized_result_path(
            "abc", model_name="m", context_size=4096, summarizer_name="map_reduce",
        ) == "/tmp/cm/summaries/abc_m_ctx4096_map_reduce.html"


def test_audio_file_path_appends_mkv():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "AUDIO_SUBCATALOGUE", "audio"):
        assert path_utils.audio_file_path("123") == "/tmp/cm/audio/123.mkv"


def test_diarized_result_path_appends_json():
    with patch.object(path_utils, "DATA_ROOT_PATH", "/tmp/cm"), \
         patch.object(path_utils, "TEXT_SUBCATALOGUE", "diarized"):
        assert path_utils.diarized_result_path("123") == \
            "/tmp/cm/diarized/123.json"
