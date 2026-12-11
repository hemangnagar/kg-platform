import pytest

from kg import transforms as t


def test_emails_fan_out_and_lowercase():
    rec = {"to": "Jeff.Hale@Enron.com, dana.marsh@enron.com"}
    assert t.evaluate("to | emails", rec) == ["jeff.hale@enron.com", "dana.marsh@enron.com"]


def test_template_with_transforms():
    rec = {"first": "jEFF", "last": "HALE"}
    assert t.evaluate_one("{first|title} {last|title}", rec) == "Jeff Hale"


def test_literal_and_number_parsing():
    assert t.evaluate_one("=Email", {}) == "Email"
    assert t.evaluate_one("amount | float", {"amount": "$1,250.50"}) == 1250.5


def test_rfc2822_dates():
    v = t.evaluate_one("date | datetime", {"date": "Mon, 14 May 2001 16:39:00 -0700 (PDT)"})
    assert str(v).startswith("2001-05-14")


def test_check_spec_catches_unknown_transform():
    assert t.check_spec("to | nope")
    assert not t.check_spec("to | emails")
