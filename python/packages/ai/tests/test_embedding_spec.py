import pytest
from tsp.ai import parse_embedding_models


def test_model_ids_keep_their_colons_and_group_by_platform():
    spec = (
        "bedrock:amazon.titan-embed-text-v2:0:1024, bedrock:cohere.embed-multilingual-v3,"
        "openrouter:vendor/model:free, openai:text-embedding-3-small:1536,"
    )
    assert parse_embedding_models(spec) == {
        "bedrock": {"amazon.titan-embed-text-v2:0": 1024, "cohere.embed-multilingual-v3": None},
        "openrouter": {"vendor/model:free": None},
        "openai": {"text-embedding-3-small": 1536},
    }
    assert parse_embedding_models("") == {}


def test_an_entry_without_a_model_is_refused():
    with pytest.raises(ValueError, match="platform:model"):
        parse_embedding_models("openai")
