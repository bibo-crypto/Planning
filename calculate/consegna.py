"""CONSEGNA (delivery date) -- one rule for ELVY, MED and EL KAMAL.

The rule runs machine by machine, never on the whole order at once, because every machine has its own coverage.

* ``base`` = the last delivery date already on the machine: the Overview's "Copertura fino al" of that machine
  (two colours a day, Fridays excluded -- ``calculate.situazione.machine_coverage_until`` -- of the colours queued
  *before* this order; a machine with nothing queued has today as its base).
* ``N`` = how many colours the new order puts on that machine.  Rows dyed together in one batch (the same bagno group:
  same PO / colour / Abbina for ELVY, the same ABBIN for MED, the same colour group and machine batch for Kamal)
  are ONE colour, because they are dyed once.
* ``N <= 24`` (``LEAD_COLOURS_LIMIT``): delivery = ``base + 14 days`` -- the minimum lead time.
* ``N > 24``: the order needs more than the lead time, so delivery = ``base`` + the days the dyeing takes
  (two colours a day, Fridays off), with NO extra 14 days.  60 colours = 30 dyeing days + about 4 Fridays = 34 days.
* Every row of that machine in the order gets that same date.  A row without a machine is delivered 14 days from today.
* An order that already asks for a later date keeps it (Ordine MED only: ELVY and Kamal orders carry no requested date);
  an earlier or empty requested date is replaced by ours.

``machine_totals`` is ``{machine number: colours already queued}`` -- the same baseline the Overview / Copertura window
shows (``situazione_logic.compute_machine_totals``).  After a machine is planned its new colours are added to its queue,
so a second order planned by the same planner starts where the first one ends.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Callable, Hashable, Iterable, Mapping, Sequence

from calculate import situazione   # attributes are read at call time, exactly as Ordine MED always did

CONSEGNA_LEAD_DAYS = 14
COLOURS_PER_DAY = 2
LEAD_COLOURS_LIMIT = 24            # up to this many colours of one order on one machine are delivered within the lead time


def production_days_end(start: date, colours: int) -> date:
    """The day the dyeing of *colours* colours ends when it starts the day AFTER *start*: two colours a day, Fridays off."""
    days_needed = (int(colours) + COLOURS_PER_DAY - 1) // COLOURS_PER_DAY
    day, done = start, 0
    while done < days_needed:
        day += timedelta(days=1)
        if day.weekday() != 4:                    # Friday
            done += 1
    return day


class ConsegnaPlanner:
    """Hands out the delivery date of every row of one order."""

    def __init__(self, machine_totals: Mapping[int, int] | None = None, today: date | None = None) -> None:
        self._totals = dict(machine_totals or {})
        self._fixed_today = today          # None = the real today (what the coverage helper uses by default)
        self._today = today or datetime.now().date()
        self._running: dict[int, int] = {}

    @property
    def default_date(self) -> date:
        """A row without a machine."""
        return self._today + timedelta(days=CONSEGNA_LEAD_DAYS)

    def machine_base(self, machine: int) -> date:
        """The machine's last delivery date: 'Copertura fino al' of the colours queued so far (today when none)."""
        queued = self._totals.get(machine, 0) + self._running.get(machine, 0)
        if queued <= 0:
            return self._today
        covered = (situazione.machine_coverage_until(queued) if self._fixed_today is None
                   else situazione.machine_coverage_until(queued, self._fixed_today))
        if covered == "-":
            return self._today
        return datetime.strptime(covered, "%Y-%m-%d").date()

    def delivery_for(self, machine: int, colours: int) -> date:
        """The date of *colours* new colours on *machine*; they are added to the machine's queue."""
        base = self.machine_base(machine)
        if colours <= LEAD_COLOURS_LIMIT:
            delivery = base + timedelta(days=CONSEGNA_LEAD_DAYS)
        else:
            delivery = production_days_end(base, colours)
        self._running[machine] = self._running.get(machine, 0) + colours
        return delivery

    def plan(self, items: Sequence[tuple[object, Hashable | None]]) -> list[date]:
        """One date per item.  Each item is ``(machine label, batch key)`` of one row of the order, in order.

        A machine label is a 3300-series code, a bare machine number, or empty.  Rows with the same batch key on a
        machine are one colour; a row whose key is None is a colour of its own.
        """
        machine_of: list[int | None] = []
        colours: dict[int, set] = {}
        for index, (label, key) in enumerate(items):
            machine = situazione.machine_number_from_label(str(label)) if label else None
            machine_of.append(machine)
            if machine is not None:
                colours.setdefault(machine, set()).add(("row", index) if key is None else ("batch", key))
        dates = {machine: self.delivery_for(machine, len(found)) for machine, found in colours.items()}
        return [dates[machine] if machine is not None else self.default_date for machine in machine_of]


def apply_order_consegna(rows: Iterable, machine_totals: Mapping[int, int] | None,
                         machine_attr: str = "macchina", today: date | None = None,
                         group_key: Callable[[object], Hashable | None] | None = None) -> None:
    """Set ``data_consegna`` (and ``data_riconsegna`` = the day before) on ELVY / Kamal order rows, in place.

    The machine of every row must already be assigned.  *group_key* gives the batch key of a row (rows with the same
    key on a machine are dyed together = one colour); the default reads the row's ``bagno_group``.
    """
    rows = list(rows)
    key_of = group_key or (lambda row: getattr(row, "bagno_group", None))
    planner = ConsegnaPlanner(machine_totals, today)
    dates = planner.plan([(getattr(row, machine_attr, None), key_of(row)) for row in rows])
    for row, delivery in zip(rows, dates):
        consegna = datetime.combine(delivery, time.min)
        row.data_consegna = consegna
        row.data_riconsegna = consegna - timedelta(days=1)
