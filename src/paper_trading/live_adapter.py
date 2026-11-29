"""Live trading adapter: DISABLED. Contains no order-submission code by design.

Live automated trading is not authorized. This module exists only so the paper engine's interface has a named,
inert counterpart. Every method raises. Building a working adapter requires, in order and each separately:
  1. the owner's explicit written authorization for live automated trading on this account;
  2. verification of the current official Kalshi API (order, cancel, position, fill endpoints), authentication and
     account permissions, and the current fee schedule;
  3. independent review (Claude and Codex) of the risk controls and execution accounting, with paper results;
  4. a separate implementation commit, separate CI, and a separate deployment step that is never automatic.
The paper engine never imports this module, and nothing switches paper mode to live mode.
"""


class LiveTradingDisabled(RuntimeError):
    pass


class LiveAdapter:
    ENABLED = False

    def __init__(self, *_, **__):
        raise LiveTradingDisabled("Live automated trading is disabled and has no implementation. Paper mode only.")
