from app.captions import (
    FULL_CAPTION_PREFIX,
    TELEGRAM_CAPTION_LIMIT,
    TELEGRAM_TEXT_LIMIT,
    build_caption_plan,
    clean_handle,
    credit_block,
    telegram_length,
)

URL = "https://www.instagram.com/reel/Code1/"
CREDIT = f"Credit: @creator\nSource: {URL}"


def test_short_caption_is_copied_with_credit():
    plan = build_caption_plan("Hello\nworld 🌍", "creator", URL)

    assert plan.media_caption == f"Hello\nworld 🌍\n\n{CREDIT}"
    assert plan.followups == ()


def test_missing_or_blank_caption_still_gets_credit_and_source():
    for caption in (None, "", "   \n\t"):
        plan = build_caption_plan(caption, "creator", URL)
        assert plan.media_caption == CREDIT
        assert plan.followups == ()


def test_unknown_handle_leaves_only_the_source_line():
    plan = build_caption_plan("Hello", None, URL)
    assert plan.media_caption == f"Hello\n\nSource: {URL}"
    assert "Credit:" not in plan.media_caption


def test_markdown_characters_are_preserved_verbatim():
    caption = "*bold* _italic_ [label](x) <tag> & `code`"
    plan = build_caption_plan(caption, "creator", URL)
    assert plan.media_caption.startswith(caption + "\n\n")


def test_clean_handle_validation_and_fallback():
    assert clean_handle("@Creator_Name") == "Creator_Name"
    assert clean_handle("Creator Name", "creator") == "creator"
    assert clean_handle("12345", "a" * 30) == "a" * 30
    assert clean_handle("a" * 31) is None
    assert clean_handle(".leadingdot") is None
    assert clean_handle("trailingdot.") is None
    assert clean_handle("Name With Spaces") is None
    assert clean_handle(None, "") is None


def test_exact_fit_stays_in_media_caption():
    available = TELEGRAM_CAPTION_LIMIT - len(CREDIT) - 2
    caption = "a" * available

    plan = build_caption_plan(caption, "creator", URL)

    assert len(plan.media_caption) == TELEGRAM_CAPTION_LIMIT
    assert plan.media_caption == f"{caption}\n\n{CREDIT}"
    assert plan.followups == ()


def test_long_caption_is_truncated_in_media_caption_and_sent_in_full():
    caption = ("Line one with emoji 😀 and *stars* _under_ [x](y)\n" * 100) + "the end"
    plan = build_caption_plan(caption, "creator", URL)

    assert telegram_length(plan.media_caption) <= TELEGRAM_CAPTION_LIMIT
    assert plan.media_caption.endswith(f"…\n\n{CREDIT}")
    assert plan.media_caption.startswith("Line one with emoji")
    assert plan.followups

    joined = "".join(plan.followups)
    assert joined == FULL_CAPTION_PREFIX + caption
    assert plan.followups[0].startswith(FULL_CAPTION_PREFIX)
    assert all(telegram_length(chunk) <= TELEGRAM_TEXT_LIMIT for chunk in plan.followups)
    assert len(plan.followups) >= 2


def test_very_long_single_line_is_chunked_with_every_chunk_within_limit():
    caption = "x" * 10000
    plan = build_caption_plan(caption, None, URL)

    assert telegram_length(plan.media_caption) <= TELEGRAM_CAPTION_LIMIT
    assert "".join(plan.followups) == FULL_CAPTION_PREFIX + caption
    assert all(telegram_length(chunk) <= TELEGRAM_TEXT_LIMIT for chunk in plan.followups)
    assert len(plan.followups) == 3


def test_whitespace_only_prefix_does_not_produce_a_bare_ellipsis_caption():
    caption = " " * 2000 + "actual text"
    plan = build_caption_plan(caption, "creator", URL)

    assert plan.media_caption == CREDIT
    assert telegram_length(plan.media_caption) <= TELEGRAM_CAPTION_LIMIT
    assert "".join(plan.followups) == FULL_CAPTION_PREFIX + caption


def test_emoji_dense_caption_is_truncated_for_utf16_units():
    # 700 emoji fit under 1024 Unicode code points, but occupy 1400 UTF-16 code units.
    caption = "😀" * 700

    plan = build_caption_plan(caption, "creator", URL)

    assert telegram_length(plan.media_caption) <= TELEGRAM_CAPTION_LIMIT
    assert plan.media_caption.endswith(f"…\n\n{CREDIT}")
    assert plan.media_caption.startswith("😀")
    assert plan.followups
    assert "".join(plan.followups) == FULL_CAPTION_PREFIX + caption
    assert all(telegram_length(chunk) <= TELEGRAM_TEXT_LIMIT for chunk in plan.followups)


def test_exact_fit_at_utf16_boundary_stays_in_media_caption():
    emoji = "😀"
    units_left = TELEGRAM_CAPTION_LIMIT - telegram_length(CREDIT) - 2
    caption = emoji * (units_left // 2) + "a" * (units_left % 2)

    plan = build_caption_plan(caption, "creator", URL)

    assert telegram_length(plan.media_caption) == TELEGRAM_CAPTION_LIMIT
    assert plan.media_caption == f"{caption}\n\n{CREDIT}"
    assert plan.followups == ()

    one_more = build_caption_plan(caption + "a", "creator", URL)
    assert telegram_length(one_more.media_caption) <= TELEGRAM_CAPTION_LIMIT
    assert one_more.media_caption.endswith(f"…\n\n{CREDIT}")
    assert one_more.followups == (FULL_CAPTION_PREFIX + caption + "a",)


def test_emoji_dense_single_line_followups_respect_utf16_limit_and_stay_whole():
    caption = "😀" * 5000

    plan = build_caption_plan(caption, None, URL)

    assert telegram_length(plan.media_caption) <= TELEGRAM_CAPTION_LIMIT
    assert "".join(plan.followups) == FULL_CAPTION_PREFIX + caption
    assert all(telegram_length(chunk) <= TELEGRAM_TEXT_LIMIT for chunk in plan.followups)
    assert len(plan.followups) == 3
    for chunk in plan.followups:
        # No UTF-16 surrogate pair was split in half.
        chunk.encode("utf-16-le")
        assert "\ud83d" not in chunk and "\ude00" not in chunk


def test_telegram_length_counts_astral_emoji_as_two_and_lone_surrogate_as_one():
    assert telegram_length("") == 0
    assert telegram_length("abc") == 3
    assert telegram_length("é") == 1
    assert telegram_length("😀") == 2
    assert telegram_length("a😀b") == 4
    assert telegram_length("\ud83d") == 1


def test_credit_block_format():
    assert credit_block("creator", URL) == CREDIT
    assert credit_block(None, URL) == f"Source: {URL}"
