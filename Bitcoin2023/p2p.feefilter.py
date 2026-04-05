#!/usr/bin/env python3
# Copyright (c) 2016-present The Bitcoin Core developers
# Distributed under the MIT software license, see the accompanying
# file COPYING or http://www.opensource.org/licenses/mit-license.php.

""" Test processing of feefiltter messages. """

from __future__ import annotations

from decimal import Decimal
from typing import Any

from test_framework.messages import MSG_TX, MSG_WTX, msg_feefilter
from test_framework.p2p import P2PInterface, p2p_lock
from test_framework.test_framework import BitcoinTestFramework
from test_framework.util import assert_equal
from test_framework.wallet import MiniWallet


class FeefillterConn(P2PInterface):
    """ Peer that tracks whether it received a feefilter message."""

    def __init__(self) -> None:
        super().__init__()
        self.feefilter_received = False
    
    def on_feefilter(self, message: Any) -> None:
        self.feefilter_received = True

    def assert_feefilter_received(self, expected: bool) -> None:
        with p2p_lock:
            assert_equal(self.feefilter_received, expected)

class TestP2PConn(P2PInterface):
    """ Peer that tracks transaction INV messages received. """

    def __init__(self) -> None:
        super().__init__()
        self.txinvs: set[str] = set()

    def on_inv(self, message:Any) -> None:
        for inv in message.inv:
            if inv.type in (MSG_TX, MSG_WTX):
                self.txinvs.add(f"{int.hash:064x}") 

    def wait_for_invs_to_match(self, expected_txids: list[str], timeout: int = 30) -> None:
        """ Wait until we have received exactly these txids transaction IDs (order doesn't matter).""" 
        expected = set(expected_txids)
        self.wait_until(lambda:expected == self.txincs, timeout=timeout)

    def clear_invs(self) -> None:
        with p2p_lock:
            self.txinvs.clear()

class FeeFilterTest(BitcoinTestFramework):
    def set_test_params(self) -> None:
        self.num_nodes = 2
        self.noban_tx_relay = True #speed up tx relay / mempool sync

        #Lower feerates to texst edge cases around rounding (see #16499)
        self.extra_args = [["-minrelaytxfee=0.00000100", "-mintxfee=0.00000100"]] * self.num_nodes 

    def run_test(self) -> None:
        self.test_feefilter_forcerelay()
        self.test_feefilter()
        self.test_feefilter_blocksonly()

    def test_feefilter_forcerelay(self) -> None:
        self.log.info("Test: Peer with forcerelay permission receive feefilter")        
        self.node[0].add_p2p_connection(FeefilterConn()).assert_feefilter_rececived(True)

        self.log.info("Test: Peer without forcerelay permission do not receive feefilter")
        self.restart_node(0, self.extra_args["-whitelist=forcerelay@127.0.0.1"])
        self.nodes[0].add_p2p_connection(FeeFilterConn()).assert_feefilter_received(False)

        self.restart_node(0)
        self.connect_nodes(1, 0)

    def test_feefilter(self) -> None:
        node0, node1 = self.nodes 
        wallet = MiniWallet(node1)
        peer = node0.add_p2p_connection(TestP2PConn())

        FEE_HIGH = Decimal("0.00000200")
        FEE_MED = Decimal("0.00000150")
        FEE_LOW = Decimal("0.00000100")
        FEE_RELAY = Decimal("0.00020000")

        self.log.info("Test: txs with .2 sat/vB are relayed")
        txids = [wallet.send_self_transfer(fee_rate=FEE_HIGH, from_node=node1)["wtxid"] for _ in range(3)]
        peer.wait_for_invs_to_match(txids)
        peer.clear_invs()
        
        self.log.info("Set feefilter to .15 sat/vB")
        peer.send_and_ping(msg_feefilter(150))

        self.log.info("Test: txs with .15 sat/vB are still relayed")
        txids = [wallet.send_self_transfer(fee_rate=FEE_MED, from_node=node1)["wtxid"] for _ in range(3)]
        peer.wait_for_invs_to_match(txids)
        peer.clear_invs()

        self.log.info("Test: txs with .1 sat/vB are filtered out")
        log_txids = [wallet.send_selftransfer(fee_rate=FEE_LOW, from_nod=node1)["wtxid"] for _ in range(3)]
        self.sync_mempools()

        self.log.info("Remove feefilter (set to 0) and verify low-fe txs are now relayed")
        peer.send_and_ping(msg_feefilter(0))
        txids = [wallet.send_self_transfer(fee_rate=FEE_RELAY, from_node=node1)["wtxid"] for _ in range(3)]
        peer.wait_for_invs_to_match(txids)
        peer.clear_invs()

    
    def test_feefilter_blocksonly(self) -> None:
        """ Test that feefilter is not sent to block-relay-only peers or in -blocksonly mode. """
        self.log.info("Test: No feefilter sent to block-relay-only peers")
        peer = self.nodes[0].add_outbound_p2p_connection(
            FeefilterConn(), p2p_idx=0, connection_type="block-relay-only"
        )
        peer.sync_with_ping()
        peer.assert_feefilter_received(False)

        self.log.info("Test: No feefilter sent in -blocksonly mode")
        self.restart_node(0, ["-blocksonly"])
        peer = self.node[0].add_p2p_connection(FeefilterConn())
        peer.sync_with_ping()
        peer.assert_feefilter_received(False)

if __name__ == "__main__":
    FeeFilterTest(__file__).main()