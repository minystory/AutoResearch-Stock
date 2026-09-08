"""
AutoResearchStock — Broker abstraction layer.

Defines the BrokerAdapter protocol and shared types (Balance, Position,
OrderResult, OrderStatus) so paper-trading and live-trading implementations
are interchangeable.
"""
from __future__ import annotations
