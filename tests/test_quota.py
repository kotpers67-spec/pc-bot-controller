import asyncio
from datetime import datetime, timedelta, timezone
import pytest

from src.core.antigravity_client import (
    AntigravityClient,
    GroupQuotaInfo,
    ModelQuotaInfo,
    QuotaBucketInfo,
    QuotaExhaustedError,
    format_cooldown_timer,
    is_quota_exhausted_error,
    parse_available_models,
    parse_quota_bucket,
    parse_quota_summary,
)


SAMPLE_QUOTA_SUMMARY_JSON = {
    "response": {
        "groups": [
            {
                "displayName": "Gemini Models",
                "description": "Models within this group: Gemini Flash, Gemini Pro",
                "buckets": [
                    {
                        "bucketId": "gemini-weekly",
                        "displayName": "Weekly Limit Remaining",
                        "description": "You have used some of your weekly limit, it will fully refresh in 6 days, 2 hours.",
                        "window": "weekly",
                        "remainingFraction": 0.42206994,
                        "resetTime": "2026-11-14T19:46:03Z"
                    },
                    {
                        "bucketId": "gemini-5h",
                        "displayName": "Five Hour Limit Remaining",
                        "description": "You have used some of your 5-hour limit, it will fully refresh in 2 hours, 29 minutes.",
                        "window": "5h",
                        "remainingFraction": 0.784505,
                        "resetTime": "2026-11-08T19:53:01Z"
                    }
                ]
            },
            {
                "displayName": "Claude and GPT models",
                "description": "Models within this group: Claude Opus, Claude Sonnet, GPT-OSS",
                "buckets": [
                    {
                        "bucketId": "3p-weekly",
                        "displayName": "Weekly Limit Remaining",
                        "window": "weekly",
                        "remainingFraction": 1.0,
                        "resetTime": "2026-11-15T17:23:15Z"
                    },
                    {
                        "bucketId": "3p-5h",
                        "displayName": "Five Hour Limit Remaining",
                        "window": "5h",
                        "remainingFraction": 1.0,
                        "resetTime": "2026-11-08T22:23:15Z"
                    }
                ]
            }
        ]
    }
}

SAMPLE_AVAILABLE_MODELS_JSON = {
    "response": {
        "models": {
            "claude-opus-4-6-thinking": {
                "displayName": "Claude Opus 4.6 (Thinking)",
                "maxTokens": 250000,
                "quotaInfo": {
                    "remainingFraction": 1.0,
                    "resetTime": "2026-11-08T22:25:06Z"
                }
            },
            "gemini-2.5-pro": {
                "displayName": "Gemini 2.5 Pro",
                "maxTokens": 1048576,
                "quotaInfo": {
                    "remainingFraction": 0.85,
                    "resetTime": "2026-11-08T20:15:00Z"
                }
            },
            "gemini-2.5-flash": {
                "displayName": "Gemini 2.5 Flash",
                "maxTokens": 1048576,
                "quotaInfo": {
                    "remainingFraction": 0.0,
                    "resetTime": "2026-11-08T21:00:00Z"
                }
            }
        }
    }
}


def test_quota_exhausted_detection():
    # HTTP and gRPC status codes
    assert is_quota_exhausted_error(429) is True
    assert is_quota_exhausted_error(8) is True
    assert is_quota_exhausted_error(200) is False
    assert is_quota_exhausted_error(500) is False

    # Exception classes
    exc = QuotaExhaustedError("Quota exhausted on RPC call", status_code=429)
    assert is_quota_exhausted_error(exc) is True

    # Error strings
    assert is_quota_exhausted_error("RESOURCE_EXHAUSTED: quota limit reached") is True
    assert is_quota_exhausted_error("HTTP 429 Too Many Requests") is True
    assert is_quota_exhausted_error("rate limit exceeded for user") is True
    assert is_quota_exhausted_error("grpc_status: 8") is True
    assert is_quota_exhausted_error("code: 8") is True
    assert is_quota_exhausted_error("quota exceeded") is True
    assert is_quota_exhausted_error("File not found error: test.txt") is False

    # Dict error representations
    assert is_quota_exhausted_error({"code": 8, "message": "out of quota"}) is True
    assert is_quota_exhausted_error({"code": 429, "message": "rate limit"}) is True
    assert is_quota_exhausted_error({"code": 0, "message": "ok"}) is False


def test_format_cooldown_timer():
    ref_time = datetime(2026, 11, 8, 17, 0, 0, tzinfo=timezone.utc)

    # Past reset time -> already reset
    past_iso = (ref_time - timedelta(minutes=5)).isoformat()
    _, text_past = format_cooldown_timer(past_iso, ref_time=ref_time)
    assert "0 мин" in text_past or "сброшен" in text_past

    # Seconds
    sec_iso = (ref_time + timedelta(seconds=45)).isoformat()
    _, text_sec = format_cooldown_timer(sec_iso, ref_time=ref_time)
    assert text_sec == "45 сек"

    # Minutes
    min_iso = (ref_time + timedelta(minutes=35)).isoformat()
    _, text_min = format_cooldown_timer(min_iso, ref_time=ref_time)
    assert text_min == "35 мин"

    # Hours and minutes
    hours_iso = (ref_time + timedelta(hours=2, minutes=29)).isoformat()
    _, text_hours = format_cooldown_timer(hours_iso, ref_time=ref_time)
    assert text_hours == "2 ч 29 мин"

    # Days and hours
    days_iso = (ref_time + timedelta(days=6, hours=2)).isoformat()
    _, text_days = format_cooldown_timer(days_iso, ref_time=ref_time)
    assert text_days == "6 дн. 2 ч"


def test_parse_quota_bucket():
    raw_bucket = {
        "bucketId": "gemini-weekly",
        "displayName": "Weekly Limit Remaining",
        "window": "weekly",
        "remainingFraction": 0.42206994,
        "resetTime": "2026-11-14T19:46:03Z",
        "description": "Weekly refresh"
    }

    bucket = parse_quota_bucket(raw_bucket)
    assert isinstance(bucket, QuotaBucketInfo)
    assert bucket.bucket_id == "gemini-weekly"
    assert bucket.window == "weekly"
    assert bucket.percentage == 42.2
    assert bucket.estimated_requests == 42
    assert bucket.reset_time == "2026-11-14T19:46:03Z"
    assert bucket.time_left_str != ""

    # Full quota (1.0)
    full_bucket = parse_quota_bucket({"remainingFraction": 1.0})
    assert full_bucket.percentage == 100.0
    assert full_bucket.estimated_requests == 100

    # Zero quota (0.0)
    zero_bucket = parse_quota_bucket({"remainingFraction": 0.0})
    assert zero_bucket.percentage == 0.0
    assert zero_bucket.estimated_requests == 0


def test_parse_quota_summary_structure():
    parsed = parse_quota_summary(SAMPLE_QUOTA_SUMMARY_JSON)
    assert "gemini" in parsed
    assert "claude_gpt" in parsed

    gemini = parsed["gemini"]
    assert isinstance(gemini, GroupQuotaInfo)
    assert gemini.group_name == "Gemini Models"
    assert gemini.weekly is not None
    assert gemini.weekly.percentage == 42.2
    assert gemini.weekly.estimated_requests == 42
    assert gemini.five_hour is not None
    assert gemini.five_hour.percentage == 78.5
    assert gemini.five_hour.estimated_requests == 78

    claude = parsed["claude_gpt"]
    assert isinstance(claude, GroupQuotaInfo)
    assert claude.group_name == "Claude and GPT models"
    assert claude.weekly is not None
    assert claude.weekly.percentage == 100.0
    assert claude.five_hour is not None
    assert claude.five_hour.percentage == 100.0


def test_parse_available_models():
    models = parse_available_models(SAMPLE_AVAILABLE_MODELS_JSON)
    assert len(models) == 3

    opus = models["claude-opus-4-6-thinking"]
    assert isinstance(opus, ModelQuotaInfo)
    assert opus.display_name == "Claude Opus 4.6 (Thinking)"
    assert opus.percentage == 100.0
    assert opus.is_available is True
    assert opus.max_tokens == 250000

    g_pro = models["gemini-2.5-pro"]
    assert g_pro.percentage == 85.0
    assert g_pro.is_available is True

    g_flash = models["gemini-2.5-flash"]
    assert g_flash.percentage == 0.0
    assert g_flash.is_available is False


@pytest.mark.asyncio
async def test_live_antigravity_quota_rpc():
    """Zero-Mocks: tests live ConnectRPC calls to RetrieveUserQuotaSummary and GetAvailableModels."""
    client = AntigravityClient()

    # Raw summary
    raw_summary = await client.retrieve_user_quota_summary()
    assert isinstance(raw_summary, dict)
    assert "groups" in raw_summary
    assert len(raw_summary["groups"]) >= 1

    # Parsed summary
    parsed_summary = await client.get_parsed_quota_summary()
    assert "gemini" in parsed_summary
    gemini_group = parsed_summary["gemini"]
    assert gemini_group.weekly is not None
    assert 0.0 <= gemini_group.weekly.percentage <= 100.0

    # Available models
    models_dict = await client.get_available_models()
    assert isinstance(models_dict, dict)
    assert "models" in models_dict
    assert len(models_dict["models"]) > 0

    # Parsed models
    parsed_models = await client.get_parsed_available_models()
    assert len(parsed_models) > 0
    # Confirm key models are present
    assert any("gemini" in m.lower() for m in parsed_models.keys())
