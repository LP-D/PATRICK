"""Import automatique des relevés déposés dans un dossier (FO20 du 25/11)."""
from __future__ import annotations

import sqlite3

from patrick.tracking import db as trackdb
from patrick.wealth import folder_import, importer, ledger

CSV = "Date;Libellé;Montant\n02/01/2026;Virement reçu;1000,00\n05/01/2026;Virement reçu;250,00\n"


def test_new_statements_are_imported_once_and_put_away(tmp_path):
    (tmp_path / "releve-janvier.csv").write_text(CSV, encoding="utf-8")
    conn = trackdb.connect()
    try:
        acc = ledger.create_account(conn, "Compte titres", "CTO", "real", "EUR")
        account_id = acc["account_id"] if isinstance(acc, dict) else acc
        out = folder_import.run(conn, str(tmp_path), account_id)
        assert out["written"] == 2 and out["files"][0]["status"] == "ok"
        assert not list(tmp_path.glob("*.csv")) and len(list((tmp_path / "importés").glob("*.csv"))) == 1
        (tmp_path / "releve-bis.csv").write_text(CSV, encoding="utf-8")            # le même relevé redéposé : rien de neuf
        again = folder_import.run(conn, str(tmp_path), account_id)
        assert again["written"] == 0 and again["files"][0]["skipped"] == 2
    finally:
        conn.close()


def test_an_unreadable_file_goes_to_refused_with_its_reason(tmp_path):
    (tmp_path / "vide.csv").write_bytes(b"")
    conn = trackdb.connect()
    try:
        acc = ledger.create_account(conn, "Compte", "CTO", "real", "EUR")
        account_id = acc["account_id"] if isinstance(acc, dict) else acc
        out = folder_import.run(conn, str(tmp_path), account_id)
        assert out["files"][0]["status"] == "refused" and list((tmp_path / "refusés").glob("*.raison.txt"))
    finally:
        conn.close()


def test_a_trade_republic_export_is_split_between_the_accounts(tmp_path):
    (tmp_path / "tr.csv").write_text(
        "date,account_type,type,asset_class,symbol,shares,price,amount,fee,description\n"
        "2024-01-02,DEFAULT,TRANSFER_INBOUND,,,,,100,,\n"
        "2024-01-03,DEFAULT,BUY,CRYPTO,AXS,10,1,-10,-1,Buy trade XF000AXS0014\n", encoding="utf-8")
    conn = trackdb.connect()
    try:
        cto = ledger.create_account(conn, "Compte titres", "CTO")
        crypto = ledger.create_account(conn, "Crypto", "AUTRE")
        assert folder_import.run(conn, str(tmp_path), cto)["written"] == 4       # both lines, and the transfer that funds the buy
        cash = {acc: sum(m["amount"] for m in ledger.list_movements(conn, acc)) for acc in (cto, crypto)}
        assert cash == {cto: 89.0, crypto: 0.0}
    finally:
        conn.close()


def _two_files(tmp_path):
    (tmp_path / "a.csv").write_text(CSV, encoding="utf-8")
    (tmp_path / "b.csv").write_text(CSV.replace("1000,00", "70,00").replace("250,00", "80,00"), encoding="utf-8")


def test_an_unexpected_error_on_one_file_does_not_stop_the_next_ones(tmp_path, monkeypatch):
    """RP2 : une erreur que le lecteur n'a pas prévue (ici un KeyError) ne concerne que son fichier."""
    _two_files(tmp_path)
    real, conn = importer.parse_csv, trackdb.connect()

    def parse(data, **kw):
        if b"1000,00" in data:
            raise KeyError("colonne")
        return real(data, **kw)
    monkeypatch.setattr(importer, "parse_csv", parse)
    try:
        out = folder_import.run(conn, str(tmp_path), ledger.create_account(conn, "Compte", "CTO"))
    finally:
        conn.close()
    assert [f["status"] for f in out["files"]] == ["refused", "ok"] and out["written"] == 2
    assert "KeyError" in out["files"][0]["reason"] and "colonne" in out["files"][0]["reason"]
    assert len(list((tmp_path / "refusés").glob("a.*.csv"))) == 1


def test_a_file_that_fails_halfway_writes_nothing(tmp_path, monkeypatch):
    _two_files(tmp_path)
    real, conn, seen = ledger._write_movement, trackdb.connect(), []

    def write(c, account_id, mv):
        seen.append(mv["amount"])
        if mv["amount"] == 250.0:
            raise RuntimeError("panne")
        return real(c, account_id, mv)
    monkeypatch.setattr(ledger, "_write_movement", write)
    try:
        acc = ledger.create_account(conn, "Compte", "CTO")
        out = folder_import.run(conn, str(tmp_path), acc)
        assert sorted(m["amount"] for m in ledger.list_movements(conn, acc)) == [70.0, 80.0]
    finally:
        conn.close()
    assert seen[:2] == [1000.0, 250.0] and [f["written"] for f in out["files"]] == [0, 2] and out["written"] == 2


def test_a_busy_database_leaves_the_file_for_the_next_run(tmp_path, monkeypatch):
    _two_files(tmp_path)
    conn = trackdb.connect()

    def locked(*a):
        raise sqlite3.OperationalError("database is locked")
    try:
        acc = ledger.create_account(conn, "Compte", "CTO")
        with monkeypatch.context() as m:
            m.setattr(ledger, "_write_movement", locked)
            out = folder_import.run(conn, str(tmp_path), acc)
        assert [f["status"] for f in out["files"]] == ["retry", "retry"] and out["written"] == 0 and len(list(tmp_path.glob("*.csv"))) == 2
        assert folder_import.run(conn, str(tmp_path), acc)["written"] == 4
    finally:
        conn.close()


def test_a_file_that_cannot_be_put_away_is_said_and_the_next_one_is_read(tmp_path, monkeypatch):
    """Un relevé encore ouvert dans Excel ne se déplace pas sous Windows."""
    _two_files(tmp_path)
    real, conn = folder_import._move, trackdb.connect()

    def move(path, sub):
        if path.name == "a.csv":
            raise PermissionError("fichier ouvert ailleurs")
        return real(path, sub)
    monkeypatch.setattr(folder_import, "_move", move)
    try:
        out = folder_import.run(conn, str(tmp_path), ledger.create_account(conn, "Compte", "CTO"))
    finally:
        conn.close()
    assert [f["written"] for f in out["files"]] == [2, 2] and (tmp_path / "a.csv").exists()
    assert out["files"][0]["status"] == "ok" and "fichier ouvert ailleurs" in out["files"][0]["reason"]
