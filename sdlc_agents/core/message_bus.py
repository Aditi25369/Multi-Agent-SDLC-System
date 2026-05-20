"""
Message Bus — Asynchronous pub/sub backbone for inter-agent communication.
Agents publish events; other agents subscribe to topics they care about.
"""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Optional
import uuid

logger = logging.getLogger(__name__)


class MessagePriority(Enum):
    LOW = 1
    NORMAL = 2
    HIGH = 3
    CRITICAL = 4


@dataclass
class Message:
    """Immutable envelope passed between agents."""
    topic: str
    sender: str
    payload: Dict[str, Any]
    message_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    priority: MessagePriority = MessagePriority.NORMAL
    reply_to: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __repr__(self):
        return f"Message(topic={self.topic!r}, sender={self.sender!r}, id={self.message_id})"


class MessageBus:
    """
    Central pub/sub message bus.
    - Agents subscribe handlers to topics.
    - When a message is published, all handlers for that topic are called.
    - Supports wildcard subscriptions via '*' prefix.
    - Thread-safe via asyncio.Queue.
    """

    def __init__(self):
        self._subscribers: Dict[str, List[Callable]] = defaultdict(list)
        self._message_history: List[Message] = []
        self._queue: asyncio.Queue = asyncio.Queue()
        self._running = False
        self._stats: Dict[str, int] = defaultdict(int)

    def subscribe(self, topic: str, handler: Callable[[Message], Any]) -> None:
        """Register a handler for a specific topic."""
        self._subscribers[topic].append(handler)
        logger.debug(f"Subscribed to topic '{topic}'")

    def unsubscribe(self, topic: str, handler: Callable) -> None:
        if handler in self._subscribers[topic]:
            self._subscribers[topic].remove(handler)

    async def publish(self, message: Message) -> None:
        """Put a message on the queue for dispatch."""
        await self._queue.put(message)
        self._message_history.append(message)
        self._stats[message.topic] += 1
        logger.info(f"📨 [{message.sender}] → [{message.topic}] | id={message.message_id}")

    async def dispatch_all(self) -> None:
        """Drain the queue, dispatching each message to subscribers."""
        while not self._queue.empty():
            message = await self._queue.get()
            await self._dispatch(message)
            self._queue.task_done()

    async def _dispatch(self, message: Message) -> None:
        handlers = list(self._subscribers.get(message.topic, []))
        handlers += list(self._subscribers.get("*", []))

        if not handlers:
            logger.warning(f"No subscribers for topic '{message.topic}'")
            return

        for handler in handlers:
            try:
                result = handler(message)
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                logger.error(f"Handler error on topic '{message.topic}': {e}", exc_info=True)

    def get_history(self, topic: Optional[str] = None) -> List[Message]:
        if topic:
            return [m for m in self._message_history if m.topic == topic]
        return list(self._message_history)

    def get_stats(self) -> Dict[str, int]:
        return dict(self._stats)

    def get_latest_payload(self, topic: str) -> Optional[Dict[str, Any]]:
        """Convenience: get the most recent payload for a topic."""
        messages = self.get_history(topic)
        return messages[-1].payload if messages else None