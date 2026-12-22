"""The shared YouTube setup guide points to the signed-in guide request."""

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from users.provider_guides import setup_guides


class YouTubeGuideTests(SimpleTestCase):
    def test_connection_guide_selects_a_successful_guide_request(self):
        guides, copy = setup_guides(None, "youtube", {})
        guide = guides[0]
        steps = [" ".join(part[1] for part in step) for step in guide["steps"]]

        self.assertIn("private window", steps[0])
        self.assertIn("Show features for web developers", steps[1])
        self.assertIn("Network", steps[2])
        self.assertIn("youtubei/v1/guide", steps[3])
        self.assertIn("successful", steps[3])
        self.assertIn("Cookie", steps[3])
        self.assertIn("Copy as cURL", steps[4])
        self.assertIn("Connect YouTube", steps[4])
        self.assertIn("Close the private window", steps[5])
        self.assertIn("password", guide["description"])

        html = render_to_string("users/providers/setup_guide.html", {
            "setup_guides": guides, "guide_copy": copy,
        })
        self.assertIn("youtubei/v1/guide", html)
        self.assertIn("Copy as cURL", html)
        self.assertIn("treat the copy like a password", html.lower())
