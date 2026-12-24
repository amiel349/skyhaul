"""The wired simulator on fake connections: exactly four threads, only the publisher
publishes, and the stop event shuts everything down."""

import threading
from collections.abc import Iterator

import pytest
from sim_support.config import sim_config
from sim_support.fakes import FakeBroker, FakeConnection
from sim_support.messages import DRONE, command
from skyhaul_contracts import Codec, MessageType
from skyhaul_drone_sim.handlers import registry
from skyhaul_drone_sim.simulator import EXIT_BROKER_UNAVAILABLE, EXIT_OK, Simulator

CFG = sim_config(drones=(DRONE,))


def encoded_arm() -> tuple[str, bytes]:
    return f"drone.{DRONE}.ARM", Codec().encode(command("ARM"))


def encoded_set_speed() -> tuple[str, bytes]:
    """A command a drone accepts in any state, as often as it is sent."""
    return f"drone.{DRONE}.SET_SPEED", Codec().encode(command("SET_SPEED"))


@pytest.fixture
def main_thread_is_the_consumer() -> Iterator[None]:
    """Name the calling thread "consumer", as __main__ does, and restore its name after."""
    me = threading.current_thread()
    name, me.name = me.name, "consumer"
    yield
    me.name = name


@pytest.mark.usefixtures("main_thread_is_the_consumer")
def test_running_simulator_has_exactly_four_threads() -> None:
    consumers, publishers = FakeBroker(), FakeBroker()
    sim = Simulator(
        CFG,
        registry=registry,
        consumer_connect=consumers.connect,
        publisher_connect=publishers.connect,
    )
    seen: list[list[str]] = []

    def started() -> list[str]:
        """The simulator's own threads: other tests' threads may still be ending."""
        return sorted(thread.name for thread in set(threading.enumerate()) - before)

    def prepare(connection: FakeConnection) -> None:
        def poll() -> None:
            seen.append(started())
            sim.stop()

        connection.on_poll = poll

    consumers.prepare = prepare
    before = set(threading.enumerate())
    assert sim.run() == EXIT_OK

    (during,) = seen
    # The calling thread is the consumer, the fourth.
    assert during == ["control-http", "publisher", "scheduler"]
    assert started() == []


def test_commands_are_answered_from_the_publisher_thread_only_and_drained_on_stop() -> None:
    consumers, publishers = FakeBroker(), FakeBroker()
    sim = Simulator(
        CFG,
        registry=registry,
        consumer_connect=consumers.connect,
        publisher_connect=publishers.connect,
    )

    def prepare(connection: FakeConnection) -> None:
        for _ in range(50):
            connection.deliver(*encoded_set_speed())
        connection.on_poll = lambda: sim.stop() if not connection.pending else None

    consumers.prepare = prepare

    assert sim.run() == EXIT_OK

    (consumer_connection,) = consumers.connections
    assert "basic_publish" not in {name for name, _ in consumer_connection.calls}
    assert consumer_connection.channels[0].acks == list(range(1, 51))
    sent = [p for c in publishers.connections for ch in c.channels for p in ch.published]
    assert len(sent) == 50
    assert {p.thread.name for p in sent} == {"publisher"}
    assert {Codec().decode(p.body).type for p in sent} == {MessageType.ACK}
    assert sim.outbox.empty()
    assert sim.publisher.dropped == 0


def test_stop_event_set_from_another_thread_ends_run_within_the_bound() -> None:
    sim = Simulator(
        CFG,
        registry=registry,
        consumer_connect=FakeBroker().connect,
        publisher_connect=FakeBroker().connect,
    )
    timer = threading.Timer(0.3, sim.stop)
    timer.start()
    done = threading.Event()
    result: list[int] = []

    def run() -> None:
        result.append(sim.run())
        done.set()

    threading.Thread(target=run, daemon=True).start()

    assert done.wait(10.0)
    assert result == [EXIT_OK]


def test_unreachable_broker_for_the_publisher_exits_non_zero() -> None:
    from skyhaul_drone_sim.amqp import BrokerUnavailable

    def refuse(timeout_s: float, stop: threading.Event | None) -> FakeConnection:
        raise BrokerUnavailable("no broker")

    sim = Simulator(CFG, registry=registry, consumer_connect=refuse, publisher_connect=refuse)

    assert sim.run() == EXIT_BROKER_UNAVAILABLE


def test_unreachable_broker_for_the_consumer_exits_non_zero() -> None:
    from skyhaul_drone_sim.amqp import BrokerUnavailable

    def refuse(timeout_s: float, stop: threading.Event | None) -> FakeConnection:
        raise BrokerUnavailable("no broker")

    sim = Simulator(
        CFG, registry=registry, consumer_connect=refuse, publisher_connect=FakeBroker().connect
    )

    assert sim.run() == EXIT_BROKER_UNAVAILABLE
    assert not sim.publisher.is_alive()
