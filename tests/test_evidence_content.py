import unittest

from ai.evidence_formats import validate_content


class TestEvidenceContent(unittest.TestCase):

    def test_txt(self):
        self.assertEqual(
            validate_content("report.txt", "업무 보고서"),
            "업무 보고서"
        )

    def test_pdf(self):
        validate_content(
            "contract.pdf", "기밀 계약서"
        )

    def test_docx(self):
        validate_content(
            "report.docx", "내부 회의록"
        )

    def test_empty_pdf(self):
        with self.assertRaises(ValueError):
            validate_content("report.pdf", "")

    def test_invalid_content_type(self):
        with self.assertRaises(ValueError):
            validate_content("report.txt", 123)

    def test_valid_csv(self):
        validate_content(
            "customers.xlsx",
            "고객명,금액\nA기업,50000\nB기업,30000"
        )

    def test_invalid_csv_columns(self):
        with self.assertRaises(ValueError):
            validate_content(
                "customers.xlsx",
                "고객명,금액\nA기업"
            )

    def test_csv_formula(self):
        with self.assertRaises(ValueError):
            validate_content(
                "customers.xlsx",
                "고객명,금액\nA기업,=1+1"
            )

    def test_valid_db(self):
        validate_content(
            "history.db",
            '{"table":"browser_history",'
            '"records":[{"url":"https://example.com"}]}'
        )

    def test_invalid_db_json(self):
        with self.assertRaises(ValueError):
            validate_content(
                "history.db", "invalid json"
            )

    def test_invalid_db_table(self):
        with self.assertRaises(ValueError):
            validate_content(
                "history.db",
                '{"table":"unknown","records":[{"id":1}]}'
            )

    def test_empty_db_records(self):
        with self.assertRaises(ValueError):
            validate_content(
                "history.db",
                '{"records":[]}'
            )

    def test_invalid_db_columns(self):
        with self.assertRaises(ValueError):
            validate_content(
                "history.db",
                '{"records":[{"url":"example.com"},{"id":1}]}'
            )


if __name__ == "__main__":
    unittest.main()