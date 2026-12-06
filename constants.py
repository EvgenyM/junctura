PARAM_MSG_MEDIA_URL = "message_media_url"
PARAM_MSG_STATUS = "message_status"
PARAM_EXTRACTOR_QUEUE = "extractor"
PARAM_TRANSCRIBER_QUEUE = "transcriber"
PARAM_SUMMARIZER_QUEUE = "summarizer"
PARAM_RESULT_QUEUE = "results"

# Pipeline stage identifiers — must match JobStage values in web/core/models.py.
STAGE_EXTRACT = "extract"
STAGE_TRANSCRIBE = "transcribe"
STAGE_SUMMARIZE = "summarize"

# Keys used in RabbitMQ task_info payloads (and HTTP API bodies for the
# same fields). Kept here so producers and consumers share one source of truth.
TASK_CONTENT_ID = "content_id"
TASK_SOURCE_URL = "source_url"
TASK_AUDIO_BUCKET = "audio_bucket"
TASK_AUDIO_BLOB_KEY = "audio_blob_key"

# Max characters of a worker-side error string to persist / forward.
# Sized to keep stack traces readable without bloating DB rows or AMQP
# message sizes.
WORKER_ERROR_MAX_CHARS = 4000

SUMMARIZER_TYPE_SIMPLE = "simple"
SUMMARIZER_TYPE_MAP_REDUCE = "map_reduce"
SUMMARIZER_TYPE_REFINE = "refine"
SUMMARIZER_TYPE_MAP_REFINE = "map_refine"
