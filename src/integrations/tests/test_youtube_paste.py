"""Offline tests for copied YouTube commands, using invented values only."""

import gzip

from django.test import SimpleTestCase

from integrations import youtube_history_api as api
from integrations.imports.helpers import MediaImportError


def webkit_quoted(value):
    """Match Web Inspector's POSIX quoting for a synthetic request field."""
    if all(" " <= char <= "~" and char != "'" for char in value):
        return "'" + value + "'"
    escapes = {"\\": "\\\\", "'": "\\'", "\n": "\\n", "\r": "\\r", "!": "\\041"}
    return "$'" + "".join(
        escapes.get(char, char if " " <= char <= "~" else f"\\x{ord(char):02x}")
        for char in value
    ) + "'"


class YouTubePasteTests(SimpleTestCase):
    def test_safari_post_with_compressed_body(self):
        """A WebKit ANSI-C body must not hide an ordinary cookie header."""
        body = gzip.compress(bytes(range(256)), mtime=0).decode("latin-1")
        self.assertIn("'", body)
        self.assertIn("\\", body)
        command = (
            "curl 'https://www.youtube.com/youtubei/v1/guide' "
            "-X 'POST' -H 'Cookie: SAPISID=synthetic; LOGIN_INFO=synthetic' "
            "-H 'Authorization: synthetic' --data-raw " + webkit_quoted(body)
        )

        self.assertEqual(
            api.parse_cookie_header(command),
            {"SAPISID": "synthetic", "LOGIN_INFO": "synthetic"},
        )

    def test_safari_ansi_c_cookie_header(self):
        """Escapes in a WebKit quoted header are decoded without running a shell."""
        header = "Cookie: SAPISID=synthetic'quoted; LOGIN_INFO=synthetic"
        command = "curl 'https://www.youtube.com/' -H " + webkit_quoted(header)

        self.assertEqual(
            api.parse_cookie_header(command),
            {"SAPISID": "synthetic'quoted", "LOGIN_INFO": "synthetic"},
        )

    def test_missing_cookie_header_is_still_rejected(self):
        """Text inside a body is never treated as a request header."""
        command = (
            "curl 'https://www.youtube.com/feed/history' "
            "--data-raw \"-H 'Cookie: SAPISID=synthetic; LOGIN_INFO=synthetic'\""
        )
        with self.assertRaisesMessage(MediaImportError, "contains no Cookie header"):
            api.parse_cookie_header(command)

    def test_malformed_command_is_not_reported_as_missing_cookies(self):
        with self.assertRaisesMessage(MediaImportError, "couldn't read that cURL"):
            api.parse_cookie_header("curl 'https://www.youtube.com/ -H unfinished")

    def test_malformed_escaped_quotes_are_rejected(self):
        for opening, escaped in (('"', r'\"'), ("$'", r"\'")):
            with self.subTest(opening=opening):
                command = "curl x --data-raw " + opening + escaped * 100_000
                with self.assertRaisesMessage(MediaImportError, "couldn't read that cURL"):
                    api.parse_cookie_header(command)

    def test_ansi_c_body_preserves_all_byte_values(self):
        body = bytes(range(256)).decode("latin-1")
        self.assertEqual(api._curl_words("curl x --data-raw " + webkit_quoted(body))[-1], body)

    def test_chrome_cookie_option_still_works(self):
        command = (
            "curl 'https://www.youtube.com/youtubei/v1/guide' -X 'POST' "
            "-b 'SAPISID=synthetic; LOGIN_INFO=synthetic' --data-raw '{\"a\":1}'"
        )
        self.assertEqual(
            api.parse_cookie_header(command),
            {"SAPISID": "synthetic", "LOGIN_INFO": "synthetic"},
        )

    def test_continuation_like_text_inside_quotes_is_preserved(self):
        """Only standalone continuations before flags are repaired."""
        body = "literal \\\n  -b synthetic \\ -H text"
        command = "curl x --data-raw '" + body + "'"
        self.assertEqual(api._curl_words(command), ["curl", "x", "--data-raw", body])

        quoted = r"curl x --data-raw 'literal \ -b text' -b 'SAPISID=synthetic; LOGIN_INFO=synthetic'"
        self.assertEqual(
            api._curl_words(quoted)[3],
            r"literal \ -b text",
        )
        self.assertEqual(
            api.parse_cookie_header(quoted),
            {"SAPISID": "synthetic", "LOGIN_INFO": "synthetic"},
        )

    def test_unquoted_flattened_continuations_before_flags(self):
        command = (
            "curl x \\ -X 'POST' \\  -H 'Cookie: SAPISID=synthetic; LOGIN_INFO=synthetic' "
            "\\ --data-raw 'literal \\ -b text'"
        )
        self.assertEqual(
            api.parse_cookie_header(command),
            {"SAPISID": "synthetic", "LOGIN_INFO": "synthetic"},
        )
        self.assertEqual(api._curl_words(command)[-1], r"literal \ -b text")
