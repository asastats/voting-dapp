"""Module comparing a final file's wallet amounts with the holdings network's indexer."""

from algosdk.error import IndexerHTTPError

from .configuration import ASASTATS_ASSET_ID


def _asset_deltas(transactions, address):
    """Return the net ASASTATS change of `address` per round, inner transfers included.

    :param transactions: indexer transactions of the address
    :type transactions: list
    :param address: seat address
    :type address: str
    :var deltas: net change by round
    :type deltas: dict
    :return: dict
    """
    deltas = {}

    def walk(transaction, confirmed_round):
        transfer = transaction.get("asset-transfer-transaction", {})
        if transfer.get("asset-id") == ASASTATS_ASSET_ID:
            change = 0
            closed = transfer.get("close-amount", 0) if transfer.get("close-to") else 0
            # `sender` is set for a clawback only
            if (transfer.get("sender") or transaction["sender"]) == address:
                change -= transfer["amount"] + closed
            if transfer["receiver"] == address:
                change += transfer["amount"]
            if transfer.get("close-to") == address:
                change += closed
            deltas[confirmed_round] = deltas.get(confirmed_round, 0) + change
        for inner in transaction.get("inner-txns", []):
            walk(inner, confirmed_round)

    for transaction in {row["id"]: row for row in transactions}.values():
        walk(transaction, transaction["confirmed-round"])
    return deltas


def _balance(indexer, address):
    """Return the address' ASASTATS balance now, 0 for an account not on chain.

    :param indexer: Algorand Indexer client instance
    :type indexer: :class:`IndexerClient`
    :param address: seat address
    :type address: str
    :return: int
    """
    try:
        account = indexer.account_info(
            address, exclude="apps-local-state,created-apps,created-assets"
        )["account"]
    except IndexerHTTPError as exception:
        if "no accounts found" not in str(exception).lower():
            raise
        return 0

    return next(
        (
            asset["amount"]
            for asset in account.get("assets", [])
            if asset["asset-id"] == ASASTATS_ASSET_ID
        ),
        0,
    )


def wallet_history(indexer, address, start_round):
    """Return the ASASTATS balance now and its changes per round since `start_round`.

    :param indexer: Algorand Indexer client instance
    :type indexer: :class:`IndexerClient`
    :param address: seat address
    :type address: str
    :param start_round: first round of the period
    :type start_round: int
    :return: two-tuple
    """
    balance = _balance(indexer, address)
    transactions, next_page = [], None
    while True:
        response = indexer.search_transactions_by_address(
            address,
            asset_id=ASASTATS_ASSET_ID,
            min_round=start_round,
            limit=1000,
            next_page=next_page,
        )
        transactions += response.get("transactions", [])
        next_page = response.get("next-token")
        if not next_page or not response.get("transactions"):
            return balance, _asset_deltas(transactions, address)


def check_wallets(data, indexer, seats):
    """Compare the file's amounts of `seats` with their wallets on chain.

    The wallet row must equal the balance at the seat's minimum round; a seat with
    nothing but a wallet must have its lowest balance in the period as the total.

    :param data: final file's content
    :type data: dict
    :param indexer: indexer of the network holding the ASASTATS
    :type indexer: :class:`IndexerClient`
    :param seats: seat addresses to check, the voters
    :type seats: iterable
    :return: two-tuple (problems, seats with ASASTATS outside the wallet)
    """
    start, end = data["start_round"], data["end_round"]
    problems, elsewhere = [], []
    for address in sorted(set(seats) & set(data["seats"])):
        seat = data["seats"][address]
        venues = seat.get("venues", {})
        if sum(venues.values()) != seat["total"]:
            problems.append(f"{address}: the file's venues don't add up to its total")
        if not start <= seat.get("minimum_round", -1) <= end:
            problems.append(
                f"{address}: the file's minimum round is outside the period"
            )
            continue

        balance, deltas = wallet_history(indexer, address, start)

        def at(block, balance=balance, deltas=deltas):
            return balance - sum(value for key, value in deltas.items() if key > block)

        wallet = venues.get("wallet", 0)
        chain = at(seat["minimum_round"])
        if chain != wallet:
            problems.append(f"{address}: wallet {wallet} in the file, {chain} on chain")
        elif wallet != seat["total"]:
            elsewhere.append(address)
        else:
            low = min(at(key) for key in {start} | {k for k in deltas if k <= end})
            if low != seat["total"]:
                problems.append(f"{address}: total {seat['total']}, chain low {low}")
    return problems, elsewhere
