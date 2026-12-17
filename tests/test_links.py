import pytest

from app.instagram import (
    InvalidInstagramLinkError,
    extract_instagram_url,
    extract_instagram_urls,
    validate_instagram_url,
)


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        (
            "https://www.instagram.com/reel/ABC_123-xyz/",
            "https://www.instagram.com/reel/ABC_123-xyz/",
        ),
        (
            "https://instagram.com/p/AbC123/?utm_source=ig_web_copy_link#frag",
            "https://www.instagram.com/p/AbC123/",
        ),
        (
            "https://www.instagram.com/reels/Code123",
            "https://www.instagram.com/reel/Code123/",
        ),
        (
            "https://www.instagram.com/some.user/tv/Code-9/",
            "https://www.instagram.com/tv/Code-9/",
        ),
        (
            "https://m.instagram.com/reel/Code1/?igsh=abc",
            "https://www.instagram.com/reel/Code1/",
        ),
        (
            "https://WWW.Instagram.com/REEL/CodeCase/",
            "https://www.instagram.com/reel/CodeCase/",
        ),
    ],
)
def test_valid_instagram_links_are_canonicalized(raw, canonical):
    assert validate_instagram_url(raw) == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "http://www.instagram.com/reel/Code1/",
        "https://www.instagram.com.evil.com/reel/Code1/",
        "https://evil.com/www.instagram.com/reel/Code1/",
        "https://notinstagram.com/reel/Code1/",
        "https://www.instagram.com@evil.com/reel/Code1/",
        "https://www.instagram.com:443/reel/Code1/",
        "https://www.instagram.com/share/reel/Code1/",
        "https://www.instagram.com/someuser/",
        "https://www.instagram.com/stories/someuser/123456/",
        "https://www.instagram.com/p/",
        "https://www.instagram.com/reel/Code1/extra",
        "https://www.instagram.com/explore/tags/cats/",
    ],
)
def test_unsupported_or_lookalike_links_are_rejected(raw):
    with pytest.raises(InvalidInstagramLinkError):
        validate_instagram_url(raw)


@pytest.mark.parametrize(
    ("text", "expected_fragment"),
    [
        ("hello there", "doesn't look like an Instagram link"),
        ("Check out https://example.com/reel/Code1/", "Only instagram.com"),
        ("http://www.instagram.com/reel/Code1/", "https://"),
        (
            " ".join(f"https://www.instagram.com/reel/C{i}/" for i in range(6)),
            "at most 1 link",
        ),
        ("https://www.instagram.com/share/reel/Code1/", "isn't a post or Reel"),
        ("https://www.instagram.com/someuser/", "isn't a post or Reel"),
    ],
)
def test_invalid_messages_get_clear_errors(text, expected_fragment):
    with pytest.raises(InvalidInstagramLinkError) as exc_info:
        extract_instagram_url(text)
    assert expected_fragment in str(exc_info.value)


def test_extracts_link_from_share_text_and_strips_trailing_punctuation():
    text = "Watch this! https://www.instagram.com/reel/Code_1/?igsh=abc)."
    assert extract_instagram_url(text) == "https://www.instagram.com/reel/Code_1/"


def test_scheme_in_host_is_not_enough():
    with pytest.raises(InvalidInstagramLinkError):
        extract_instagram_url("https://evil.example/?next=https://www.instagram.com/reel/Code1/")


def test_multiple_links_are_returned_in_order_without_duplicates():
    text = (
        "one https://www.instagram.com/reel/A1/ and "
        "https://www.instagram.com/p/B2/?igsh=x and again https://www.instagram.com/reel/A1/"
    )
    assert extract_instagram_urls(text) == [
        "https://www.instagram.com/reel/A1/",
        "https://www.instagram.com/p/B2/",
    ]


def test_multiple_links_reject_one_invalid_entry():
    text = "https://www.instagram.com/reel/A1/ https://example.com/reel/B2/"
    with pytest.raises(InvalidInstagramLinkError) as exc_info:
        extract_instagram_urls(text)
    assert "Only instagram.com" in str(exc_info.value)


def test_up_to_five_links_are_allowed():
    urls = [f"https://www.instagram.com/reel/C{i}/" for i in range(5)]
    assert extract_instagram_urls(" ".join(urls)) == urls


def test_extract_single_link_helper_still_rejects_two_links():
    with pytest.raises(InvalidInstagramLinkError) as exc_info:
        extract_instagram_url("https://www.instagram.com/reel/A1/ https://www.instagram.com/p/B2/")
    assert "at most 1 link" in str(exc_info.value)
