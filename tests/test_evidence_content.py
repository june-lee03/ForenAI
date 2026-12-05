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

    def test_csv_formula_as_text(self):
        content = "고객명,금액\nA기업,=1+1"

        self.assertEqual(
            validate_content("customers.xlsx", content),
            content
        )

    def test_csv_negative_number(self):
        validate_content(
            "account.xlsx",
            "항목,금액\n지출,-50000"
        )

    def test_duplicate_csv_header(self):
        with self.assertRaises(ValueError):
            validate_content(
                "report.xlsx",
                "Name,name\nA,B"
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
                '{"table":"unknown","records":[{"message":"test"}]}'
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
                '{"records":[{"url":"example.com"},{"title":"test"}]}'
            )

    def test_reserved_db_column(self):
        with self.assertRaises(ValueError):
            validate_content(
                "history.db",
                '{"records":[{"id":1,"message":"test"}]}'
            )

    def test_duplicate_db_column(self):
        with self.assertRaises(ValueError):
            validate_content(
                "history.db",
                '{"records":[{"URL":"a","url":"b"}]}'
            )

    def test_invalid_db_column_name(self):
        with self.assertRaises(ValueError):
            validate_content(
                "history.db",
                '{"records":[{"접속 주소":"example.com"}]}'
            )

    def test_file_events_table(self):
        validate_content(
            "events.db",
            '{"table":"file_events",'
            '"records":[{"filename":"report.pdf"}]}'
        )

    def test_email_logs_table(self):
        validate_content(
            "emails.db",
            '{"table":"email_logs",'
            '"records":[{"sender":"user@example.com"}]}'
        )

    def test_invalid_db_float(self):
        with self.assertRaises(ValueError):
            validate_content(
                "records.db",
                '{"records":[{"amount":NaN}]}'
            )


if __name__ == "__main__":
    unittest.main()