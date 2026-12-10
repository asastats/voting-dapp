"""Testing module for :py:mod:`dapp.wallets` module."""

import pytest
from algosdk.error import IndexerHTTPError

from dapp import wallets
from dapp.configuration import ASASTATS_ASSET_ID

SEAT, OTHER, THIRD = "SEAT", "OTHER", "THIRD"


def _transfer(id_, round_, sent_by, receiver, amount, **transfer):
    return {
        "id": id_,
        "confirmed-round": round_,
        "sender": sent_by,
        "asset-transfer-transaction": {
            "asset-id": ASASTATS_ASSET_ID,
            "receiver": receiver,
            "amount": amount,
            **transfer,
        },
    }


def _indexer(mocker, balance, *pages):
    indexer = mocker.MagicMock()
    indexer.account_info.return_value = {
        "account": {
            "assets": [
                {"asset-id": 7, "amount": 1},
                {"asset-id": ASASTATS_ASSET_ID, "amount": balance},
            ]
        }
    }
    indexer.search_transactions_by_address.side_effect = [
        {"transactions": page, "next-token": "n"} for page in pages
    ] + [{"transactions": []}]
    return indexer


def _file(total, venues, minimum_round=150):
    return {
        "start_round": 100,
        "end_round": 200,
        "seats": {
            SEAT: {"total": total, "venues": venues, "minimum_round": minimum_round},
            OTHER: {"total": 1, "venues": {}, "minimum_round": 0},  # didn't vote
        },
    }


class TestWalletsHistory:
    """Testing class for :py:func:`dapp.wallets.wallet_history`."""

    def test_wallets_history_counts_each_transfer_once(self, mocker):
        sent = _transfer("A", 110, SEAT, OTHER, 5)
        indexer = _indexer(
            mocker, 40, [sent], [sent, _transfer("B", 111, OTHER, SEAT, 2)]
        )
        assert wallets.wallet_history(indexer, SEAT, 100) == (40, {110: -5, 111: 2})

    def test_wallets_history_counts_closing_and_clawback(self, mocker):
        closing = {"close-to": THIRD, "close-amount": 7}
        received = {"close-to": SEAT, "close-amount": 9}
        rows = [
            _transfer("A", 110, SEAT, OTHER, 5, **closing),
            _transfer("B", 111, OTHER, THIRD, 1, **received),
            _transfer("C", 112, THIRD, OTHER, 3, sender=SEAT),
        ]
        assert wallets.wallet_history(_indexer(mocker, 0, rows), SEAT, 100)[1] == {
            110: -12,
            111: 9,
            112: -3,
        }

    def test_wallets_history_includes_inner_transfers(self, mocker):
        inner = _transfer("", 0, OTHER, SEAT, 4)
        root = {
            "id": "A",
            "confirmed-round": 120,
            "sender": SEAT,
            "inner-txns": [inner],
        }
        assert wallets.wallet_history(_indexer(mocker, 9, [root]), SEAT, 100) == (
            9,
            {120: 4},
        )

    def test_wallets_history_of_a_missing_account(self, mocker):
        indexer = _indexer(mocker, 0)
        indexer.account_info.side_effect = IndexerHTTPError("no accounts found for")
        assert wallets.wallet_history(indexer, SEAT, 100) == (0, {})

    def test_wallets_history_raises_other_errors(self, mocker):
        indexer = _indexer(mocker, 0)
        indexer.account_info.side_effect = IndexerHTTPError("rate limited")
        with pytest.raises(IndexerHTTPError, match="rate limited"):
            wallets.wallet_history(indexer, SEAT, 100)

    def test_wallets_history_stops_without_next_token(self, mocker):
        indexer = _indexer(mocker, 3)
        indexer.account_info.return_value = {"account": {}}
        assert wallets.wallet_history(indexer, SEAT, 100) == (0, {})


class TestWalletsCheck:
    """Testing class for :py:func:`dapp.wallets.check_wallets`."""

    def _check(self, mocker, data, balance, *rows):
        return wallets.check_wallets(
            data, _indexer(mocker, balance, list(rows)), [SEAT, "NOT IN FILE"]
        )

    def test_wallets_check_agrees(self, mocker):
        # 30 at the start, 10 from round 150, 25 from round 160
        rows = (
            _transfer("A", 150, SEAT, OTHER, 20),
            _transfer("B", 160, OTHER, SEAT, 15),
            _transfer("C", 201, SEAT, OTHER, 25),  # after the period
        )
        data = _file(10, {"wallet": 10})
        assert self._check(mocker, data, 0, *rows) == ([], [])

    def test_wallets_check_finds_an_inflated_wallet(self, mocker):
        assert self._check(mocker, _file(99, {"wallet": 99}), 10) == (
            [f"{SEAT}: wallet 99 in the file, 10 on chain"],
            [],
        )

    def test_wallets_check_finds_a_lower_round(self, mocker):
        dip = (
            _transfer("A", 170, SEAT, OTHER, 20),
            _transfer("B", 180, OTHER, SEAT, 20),
        )
        assert self._check(mocker, _file(30, {"wallet": 30}), 30, *dip) == (
            [f"{SEAT}: total 30, chain low 10"],
            [],
        )

    def test_wallets_check_names_seats_holding_elsewhere(self, mocker):
        data = _file(30, {"wallet": 10, "lp 5": 20})
        assert self._check(mocker, data, 10) == ([], [SEAT])

    def test_wallets_check_finds_venues_not_adding_up(self, mocker):
        data = _file(99, {"wallet": 10})
        assert self._check(mocker, data, 10)[0] == [
            f"{SEAT}: the file's venues don't add up to its total"
        ]

    @pytest.mark.parametrize("minimum_round", [99, 201])
    def test_wallets_check_finds_a_round_outside(self, mocker, minimum_round):
        data = _file(10, {"wallet": 10}, minimum_round)
        assert self._check(mocker, data, 10) == (
            [f"{SEAT}: the file's minimum round is outside the period"],
            [],
        )
