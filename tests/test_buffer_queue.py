"""缓冲区按品种索引队列（``_ItemQueue``）的语义回归。

原实现是 ``deque`` + 线性扫描（十万级批量 + 多品种图上近似二次复杂度）；
改为索引结构后，用参考实现做随机对拍，锁定以下语义：
- 先进先出：``popleft`` / ``head`` / 按序迭代；
- 非严格取料：取「这些品种中最早入队的一件」；
- 严格 FIFO：从队首起连续属于可接受品种的件数；
- 下游分派用的品种去重顺序：按各自最早一件的入队先后，每个品种只出现一次。
"""

from __future__ import annotations

import random
from collections import deque

from backend.sim_engine import _Item, _ItemQueue


def _item(pi: int, step: float = 0.0) -> _Item:
    return _Item(product_idx=pi, entered_at=step)


def test_basic_order_and_len() -> None:
    q = _ItemQueue()
    assert not q
    assert len(q) == 0
    items = [_item(i % 3, float(i)) for i in range(7)]
    for it in items:
        q.append(it)
    assert len(q) == 7
    assert bool(q)
    assert q.head() is items[0]
    assert list(q) == items
    assert q.popleft() is items[0]
    assert len(q) == 6
    assert list(q) == items[1:]


def test_first_for_picks_earliest_accepted() -> None:
    q = _ItemQueue()
    seq = [0, 1, 1, 0, 2, 1, 0]
    items = [_item(p, float(i)) for i, p in enumerate(seq)]
    for it in items:
        q.append(it)
    assert q.first_key_for({1, 2}) is not None
    assert q.pop_first_for({1, 2}) is items[1]
    assert q.pop_first_for({2}) is items[4]
    assert q.pop_first_for({2}) is None
    assert q.count_for({0}) == 3
    assert q.count_for({1}) == 2
    assert q.has_for({2}) is False
    assert q.has_for({0, 2}) is True
    assert [it.product_idx for it in q] == [0, 1, 0, 1, 0]


def test_strict_count_and_distinct_products() -> None:
    q = _ItemQueue()
    for i, p in enumerate([1, 1, 0, 1, 2]):
        q.append(_item(p, float(i)))
    assert q.strict_count_for({1}, 5) == 2
    assert q.strict_count_for({1}, 2) == 2
    assert q.strict_count_for({0, 1}, 5) == 4
    assert q.distinct_products_in_order() == [1, 0, 2]


def test_random_equivalence_with_reference() -> None:
    rng = random.Random(20261222)
    q = _ItemQueue()
    ref: deque[_Item] = deque()
    for step in range(4000):
        op = rng.random()
        if op < 0.45:
            it = _item(rng.randrange(4), float(step))
            q.append(it)
            ref.append(it)
        elif op < 0.60:
            if ref:
                assert q.popleft() is ref.popleft()
            else:
                assert not q
        elif op < 0.85:
            acc = set(rng.sample(range(4), rng.randrange(1, 5)))
            want = next((it for it in ref if it.product_idx in acc), None)
            got = q.pop_first_for(acc)
            assert got is want
            if want is not None:
                for i, it in enumerate(ref):
                    if it is want:
                        del ref[i]
                        break
        else:
            acc = set(rng.sample(range(4), rng.randrange(1, 5)))
            assert q.has_for(acc) == any(it.product_idx in acc for it in ref)
            assert q.count_for(acc) == sum(1 for it in ref if it.product_idx in acc)
            expect = any(it.product_idx in acc for it in ref)
            assert (q.first_key_for(acc) is not None) == expect
            limit = rng.randrange(1, 6)
            cnt = 0
            for it in ref:
                if it.product_idx not in acc:
                    break
                cnt += 1
                if cnt >= limit:
                    break
            assert q.strict_count_for(acc, limit) == cnt
            seen: list[int] = []
            for it in ref:
                if it.product_idx not in seen:
                    seen.append(it.product_idx)
            assert q.distinct_products_in_order() == seen
        assert len(q) == len(ref)
        assert bool(q) == bool(ref)
        if ref:
            assert q.head() is ref[0]
    assert list(q) == list(ref)
