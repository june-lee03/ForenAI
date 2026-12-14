import unittest
from service.public_links import normalize_origin, assignment_url

class PublicLinkTests(unittest.TestCase):
    def test_https_default_port(self):
        self.assertEqual(assignment_url('https://demo.trycloudflare.com/', 'a'*43), 'https://demo.trycloudflare.com/?assignment='+'a'*43)
    def test_local(self):
        self.assertEqual(normalize_origin('http://localhost:8502'), 'http://localhost:8502')
    def test_invalid(self):
        for url in ['http://public.example.com', 'https://user:pass@example.com','https://example.com/path','https://example.com/?x=1','https://example.com/#x','https://example.com:99999','https://exa mple.com','https://example.com\\evil']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize_origin(url)
    def test_invalid_token(self):
        with self.assertRaises(ValueError):
            assignment_url('https://example.com','abc&x=1')
