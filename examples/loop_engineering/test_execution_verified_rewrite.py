import sqlite3

from loop_engineering.execution_verified_rewrite import history_for_prompt, optimize

SLOW = """SELECT c.name,
       (SELECT SUM(o.amount) FROM orders o WHERE o.customer_id = c.id) AS total
FROM customers c"""

FAST_EQUIVALENT = """SELECT c.name, t.total
FROM customers c LEFT JOIN (SELECT customer_id, SUM(amount) AS total FROM orders GROUP BY customer_id) t
  ON t.customer_id = c.id"""

FAST_BUT_WRONG = """SELECT c.name, SUM(o.amount) AS total
FROM customers c JOIN orders o ON o.customer_id = c.id GROUP BY c.name"""  # drops customers with no orders

BROKEN = "SELECT name, total FROM customer_totals"  # table doesn't exist

# Deterministic stand-in for timing, so the test isn't flaky. In real use, time the query.
COST = {SLOW: 100.0, FAST_EQUIVALENT: 20.0, FAST_BUT_WRONG: 5.0, BROKEN: 1.0}


def db():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL);
        INSERT INTO customers VALUES (1, 'Asha'), (2, 'Ben'), (3, 'Chen');
        INSERT INTO orders VALUES (1, 1, 50), (2, 1, 25), (3, 2, 10);
    """)
    return conn


def scripted(*candidates):
    seen_histories = []

    def propose(original, history):
        seen_histories.append(list(history))
        return candidates[min(len(history), len(candidates) - 1)]

    propose.histories = seen_histories
    return propose


def run(*candidates, **kw):
    conn = db()
    return optimize(SLOW, lambda q: conn.execute(q).fetchall(), COST.__getitem__, scripted(*candidates), **kw)


def test_a_faster_query_with_different_results_is_never_accepted():
    out = run(FAST_BUT_WRONG, budget=1)
    assert out.best == SLOW
    assert out.attempts[0].verdict == "different result"


def test_a_verified_faster_equivalent_is_kept():
    out = run(FAST_BUT_WRONG, BROKEN, FAST_EQUIVALENT, budget=3)
    assert out.best == FAST_EQUIVALENT
    assert [a.verdict for a in out.attempts] == ["different result", "error", "improved"]
    assert out.speedup == 5.0


def test_failures_are_fed_back_to_the_model():
    propose = scripted(BROKEN, FAST_EQUIVALENT)
    conn = db()
    optimize(SLOW, lambda q: conn.execute(q).fetchall(), COST.__getitem__, propose, budget=2)
    assert propose.histories[1][0].verdict == "error"
    assert "no such table" in history_for_prompt(propose.histories[1])


def test_gains_within_noise_are_not_accepted():
    conn = db()
    noisy = {SLOW: 100.0, FAST_EQUIVALENT: 95.0}
    out = optimize(SLOW, lambda q: conn.execute(q).fetchall(), noisy.__getitem__, scripted(FAST_EQUIVALENT), budget=1)
    assert out.best == SLOW and out.attempts[0].verdict == "not faster"


def test_budget_is_respected_and_the_original_stands_without_a_win():
    out = run(BROKEN, budget=4)
    assert len(out.attempts) == 4 and out.best == SLOW and out.speedup == 1.0


def test_cost_is_the_median_of_repeats():
    conn = db()
    samples = iter([100, 100, 100, 5, 30, 31])  # baseline x3, then one lucky outlier
    out = optimize(SLOW, lambda q: conn.execute(q).fetchall(), lambda q: next(samples),
                   scripted(FAST_EQUIVALENT), budget=1, repeats=3)
    assert out.best_cost == 30
