import unittest

from unittest.mock import patch

from ai.evidence_formats import (
    get_extension,
    get_supported_extensions,
    is_supported_extension,
    get_evidence_format,
    build_evidence_prompt,
    PLANNED_EXTENSIONS
)


class TestEvidenceFormats(unittest.TestCase):

    def test_get_extension(self):
        self.assertEqual(
            get_extension("report.TXT"), ".txt"
        )

    def test_supported_extensions(self):
        self.assertEqual(
            set(get_supported_extensions()),
            {".txt", ".pdf", ".docx", ".xlsx", ".db"}
        )

    def test_supported_file(self):
        for extension in PLANNED_EXTENSIONS:
            with self.subTest(extension=extension):
                self.assertTrue(
                    is_supported_extension(
                        "report" + extension
                    )
                )

    def test_unsupported_file(self):
        self.assertFalse(
            is_supported_extension("program.exe")
        )

    def test_planned_extensions(self):
        self.assertEqual(
            PLANNED_EXTENSIONS,
            {".txt", ".pdf", ".docx", ".xlsx", ".db"}
        )

    def test_get_evidence_format(self):
        self.assertEqual(
            get_evidence_format("report.pdf")["name"],
            "PDF 문서"
        )

    def test_invalid_format(self):
        with self.assertRaises(ValueError):
            get_evidence_format("program.exe")

    def test_build_evidence_prompt(self):
        prompt = build_evidence_prompt()

        for extension in PLANNED_EXTENSIONS:
            self.assertIn(extension, prompt)

    def test_format_copy(self):
        result = get_evidence_format("report.txt")
        result["name"] = "TEST"

        self.assertEqual(
            get_evidence_format("report.txt")["name"],
            "텍스트 문서"
        )

    def test_txt_only_mode(self):
        with patch(
            "ai.evidence_formats.SUPPORTED_EXTENSIONS",
            frozenset({".txt"})
        ):
            self.assertTrue(
                is_supported_extension("report.txt")
            )

            self.assertFalse(
                is_supported_extension("report.pdf")
            )

            prompt = build_evidence_prompt()

            self.assertIn(".txt", prompt)
            self.assertNotIn(".pdf", prompt)


if __name__ == "__main__":
    unittest.main()