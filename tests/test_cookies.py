from app.instagram import check_instagram_cookie_file

HEADER = "# Netscape HTTP Cookie File\n"
SESSION_COOKIE = "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t1999999999\tsessionid\tabc%3Asecret-value\n"
CSRF_COOKIE = "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t1999999999\tcsrftoken\tcsrf-value\n"


def write_cookie_file(tmp_path, *lines):
    path = tmp_path / "instagram_cookies.txt"
    path.write_text(HEADER + "".join(lines), encoding="utf-8")
    return path


def test_valid_httponly_session_cookie_is_accepted(tmp_path):
    path = write_cookie_file(tmp_path, CSRF_COOKIE, SESSION_COOKIE)
    assert check_instagram_cookie_file(path) is None


def test_valid_session_cookie_on_www_or_bare_domain_is_accepted(tmp_path):
    for domain in (".www.instagram.com", "instagram.com"):
        path = write_cookie_file(
            tmp_path,
            f"{domain}\tTRUE\t/\tTRUE\t1999999999\tsessionid\tsecret\n",
        )
        assert check_instagram_cookie_file(path) is None


def test_session_cookie_without_httponly_prefix_is_accepted(tmp_path):
    path = write_cookie_file(
        tmp_path,
        ".instagram.com\tTRUE\t/\tTRUE\t1999999999\tsessionid\tsecret\n",
    )
    assert check_instagram_cookie_file(path) is None


def test_missing_sessionid_reports_safe_reason(tmp_path):
    path = write_cookie_file(tmp_path, CSRF_COOKIE)
    reason = check_instagram_cookie_file(path)
    assert reason is not None
    assert "no Instagram sessionid" in reason
    assert "csrf-value" not in reason


def test_sessionid_for_lookalike_domains_is_rejected(tmp_path):
    for domain in (".evilinstagram.com", ".instagram.com.evil.com", ".example.com"):
        path = write_cookie_file(
            tmp_path,
            f"{domain}\tTRUE\t/\tTRUE\t1999999999\tsessionid\tsecret\n",
        )
        reason = check_instagram_cookie_file(path)
        assert reason is not None
        assert "no Instagram sessionid" in reason


def test_unparseable_file_is_rejected(tmp_path):
    path = tmp_path / "instagram_cookies.txt"
    path.write_text("sessionid=secret-value\n", encoding="utf-8")
    reason = check_instagram_cookie_file(path)
    assert reason == "the cookies file isn't in Netscape cookies.txt format"


def test_empty_file_is_rejected(tmp_path):
    path = tmp_path / "empty_cookies.txt"
    path.write_text("", encoding="utf-8")
    assert check_instagram_cookie_file(path) == "the cookies file is empty"


def test_header_only_file_is_rejected_as_unparseable(tmp_path):
    path = write_cookie_file(tmp_path)
    assert check_instagram_cookie_file(path) == "the cookies file isn't in Netscape cookies.txt format"


def test_missing_file_none_and_directory_are_rejected(tmp_path):
    assert check_instagram_cookie_file(None) == "no cookies file is configured"
    assert check_instagram_cookie_file(tmp_path / "missing.txt") == "the cookies file is missing"
    assert check_instagram_cookie_file(tmp_path) == "the cookies file is missing"


def test_dotenv_style_comments_and_blank_lines_are_ignored(tmp_path):
    path = write_cookie_file(tmp_path, "\n", "# a comment\n", SESSION_COOKIE, "\n")
    assert check_instagram_cookie_file(path) is None
