"""Testing module for :py:mod:`dapp.deploy` module."""

import json

import pytest
from algosdk.account import generate_account
from algosdk.atomic_transaction_composer import AccountTransactionSigner
from algosdk.logic import get_application_address

from dapp import deploy


class TestDeploy:
    """Testing class for :py:mod:`dapp.deploy` functions."""

    def test_deploy_algod_client(self, mocker):
        mocked_client = mocker.patch("dapp.deploy.AlgodClient")
        env = {"algod_token_testnet": "token", "algod_address_testnet": "address"}
        assert deploy.algod_client(env, "testnet") == mocked_client.return_value
        mocked_client.assert_called_once_with("token", "address")

    def test_deploy_indexer_client(self, mocker):
        mocked_client = mocker.patch("dapp.deploy.IndexerClient")
        env = {"indexer_token_mainnet": "token", "indexer_address_mainnet": "address"}
        assert deploy.indexer_client(env, "mainnet") == mocked_client.return_value
        mocked_client.assert_called_once_with("token", "address")

    def test_deploy_deploy_app_records_app_id(self, mocker, tmp_path):
        specification = {"byteCode": {"approval": "YXBw", "clear": "Y2xl"}}
        (tmp_path / "VotingDApp.arc56.json").write_text(json.dumps(specification))
        mocker.patch("dapp.deploy.ARTIFACTS", tmp_path)
        mocker.patch("dapp.deploy.environment_variables", return_value={})
        client = mocker.patch("dapp.deploy.algod_client").return_value
        parameters = mocker.patch("dapp.deploy.admin_parameters").return_value
        mocked_keys = mocker.patch("dapp.deploy.check_separate_keys")
        mocked_create = mocker.patch(
            "dapp.deploy.create_app", return_value=(505, "genesis")
        )

        returned = deploy.deploy_app(network="mainnet")

        assert returned == 505
        mocked_create.assert_called_once_with(
            client,
            parameters,
            b"app",
            b"cle",
            mocker.ANY,
            3647489997,
            1,
            150_000,
            30_000,
        )
        mocked_keys.assert_called_once_with(
            client, parameters.__getitem__.return_value, 3647489997
        )
        assert json.loads((tmp_path / "VotingDApp.arc56.json").read_text()) == {
            **specification,
            "networks": {"genesis": {"appID": 505}},
        }

    def test_deploy_deploy_app_on_testnet_may_share_the_key(self, mocker, tmp_path):
        (tmp_path / "VotingDApp.arc56.json").write_text("{}")
        mocker.patch("dapp.deploy.ARTIFACTS", tmp_path)
        for name in ("environment_variables", "algod_client", "admin_parameters"):
            mocker.patch(f"dapp.deploy.{name}")
        mocker.patch("dapp.deploy.program_bytes", return_value=(b"a", b"c"))
        mocked_keys = mocker.patch("dapp.deploy.check_separate_keys")
        mocker.patch("dapp.deploy.create_app", return_value=(7, "genesis"))
        assert deploy.deploy_app() == 7
        mocked_keys.assert_not_called()

    @pytest.mark.parametrize(
        "admin_key,creator_key,refused",
        [
            (None, None, False),
            ("COLD", None, False),
            ("CREATOR", None, True),
            (None, "ADMIN", True),
            ("COLD", "COLD", True),
        ],
    )
    def test_deploy_check_separate_keys(self, mocker, admin_key, creator_key, refused):
        keys = {"ADMIN": admin_key, "CREATOR": creator_key}
        client = mocker.MagicMock()
        client.application_info.return_value = {"params": {"creator": "CREATOR"}}
        client.account_info.side_effect = lambda address: (
            {"auth-addr": keys[address]} if keys[address] else {}
        )
        if not refused:
            deploy.check_separate_keys(client, "ADMIN", 9)
            return
        with pytest.raises(ValueError, match="signs with the same key"):
            deploy.check_separate_keys(client, "ADMIN", 9)

    def test_deploy_fund_app_pays_the_application_account(self, mocker):
        private_key, address = generate_account()
        mocker.patch("dapp.deploy.environment_variables", return_value={})
        client = mocker.patch("dapp.deploy.algod_client").return_value
        client.suggested_params.return_value = mocker.MagicMock(
            fee=1000, first=1, last=2, gh="gh", gen="gen", flat_fee=True, min_fee=1000
        )
        signer = AccountTransactionSigner(private_key)
        mocker.patch(
            "dapp.deploy.admin_parameters",
            return_value={"sender": address, "signer": signer},
        )
        mocked_txn = mocker.patch("dapp.deploy.PaymentTxn")
        mocked_sign = mocker.patch("dapp.deploy.sign_transaction_with_signer")

        returned = deploy.fund_app(505, amount=7)

        mocked_txn.assert_called_once_with(
            sender=address,
            sp=client.suggested_params.return_value,
            receiver=get_application_address(505),
            amt=7,
        )
        mocked_sign.assert_called_once_with(mocked_txn.return_value, signer)
        client.send_transaction.assert_called_once_with(mocked_sign.return_value)
        assert returned == client.send_transaction.return_value
