# -*- coding: utf-8 -*-
"""
optimizer.py —— 行程顺序优化

对应概述里的核心算法之一"行程顺序优化"：
  - 地点 <= 12 个：状态压缩动态规划（Held-Karp），求精确最优顺序
  - 地点更多：遗传算法，求近似解
  - 实在算不动：最近邻贪心兜底
目标是：从固定起点出发，走遍所有地点，让总路程（距离）最短。
"""

from __future__ import annotations

import math
import random
from typing import Dict, List, Sequence, Tuple

from ..config import (EXACT_SOLVER_LIMIT, GA_GENERATIONS, GA_MUTATION_RATE,
                      GA_POP_SIZE)

DistanceMatrix = Dict[str, Dict[str, float]]


def _path_length(order: Sequence[str], dist: DistanceMatrix) -> float:
    """算一条访问路径的总距离。"""
    return sum(dist[a][b] for a, b in zip(order, order[1:]))


def nearest_neighbor(ids: List[str], dist: DistanceMatrix,
                     start: str) -> List[str]:
    """最近邻贪心：每次去离当前最近的没去过的地方。保证有解。"""
    remaining = set(ids)
    remaining.discard(start)
    order = [start]
    cur = start
    while remaining:
        nxt = min(remaining, key=lambda x: dist[cur].get(x, math.inf))
        order.append(nxt)
        remaining.remove(nxt)
        cur = nxt
    return order


def exact_bitmask_dp(ids: List[str], dist: DistanceMatrix,
                     start: str) -> List[str]:
    """
    状态压缩 DP（Held-Karp）求精确最优顺序。

    dp[mask][j] = 从 start 出发，访问集合 mask 中的点，最后停在 j 的最小距离。
    mask 用二进制位表示"哪些点去过"。复杂度 O(2^n * n^2)，n<=12 完全没问题。
    """
    others = [x for x in ids if x != start]
    n = len(others)
    if n == 0:
        return [start]

    index = {pid: i for i, pid in enumerate(others)}
    INF = math.inf
    # dp[mask][j]，j 是 others 里的下标
    dp = [[INF] * n for _ in range(1 << n)]
    parent = [[-1] * n for _ in range(1 << n)]

    # 初始化：从 start 直接到每个点
    for j, pid in enumerate(others):
        dp[1 << j][j] = dist[start].get(pid, INF)

    # 状态转移：往已访问集合里加一个新点
    for mask in range(1 << n):
        for j in range(n):
            if not (mask >> j) & 1 or dp[mask][j] == INF:
                continue
            for k in range(n):
                if (mask >> k) & 1:
                    continue
                new_mask = mask | (1 << k)
                cost = dp[mask][j] + dist[others[j]].get(others[k], INF)
                if cost < dp[new_mask][k]:
                    dp[new_mask][k] = cost
                    parent[new_mask][k] = j

    # 找终点：访问全部点后距离最小的那个
    full = (1 << n) - 1
    last = min(range(n), key=lambda j: dp[full][j])

    # 回溯路径
    rev_order: List[str] = []
    mask, j = full, last
    while j != -1:
        rev_order.append(others[j])
        prev = parent[mask][j]
        mask ^= (1 << j)
        j = prev
    rev_order.reverse()
    return [start] + rev_order


def genetic_algorithm(ids: List[str], dist: DistanceMatrix, start: str,
                      pop_size: int = GA_POP_SIZE,
                      generations: int = GA_GENERATIONS,
                      mutation_rate: float = GA_MUTATION_RATE) -> List[str]:
    """
    遗传算法求近似最优顺序（适合地点较多时）。

    基因 = 一个访问顺序；适应度 = 路径越短越好。
    流程：初始化种群 -> 选择 -> 交叉 -> 变异 -> 迭代。
    """
    others = [x for x in ids if x != start]
    n = len(others)
    if n <= 1:
        return [start] + others

    def fitness(order: List[str]) -> float:
        return 1.0 / (_path_length(order, dist) + 1e-9)

    def random_individual() -> List[str]:
        g = others[:]
        random.shuffle(g)
        return g

    pop = [random_individual() for _ in range(pop_size)]

    for _ in range(generations):
        # 评估 + 轮盘赌选择
        fits = [fitness(ind) for ind in pop]
        total_f = sum(fits)
        if total_f <= 0:
            break
        probs = [f / total_f for f in fits]

        def select() -> List[str]:
            r = random.random()
            acc = 0.0
            for ind, p in zip(pop, probs):
                acc += p
                if r <= acc:
                    return ind[:]
            return pop[-1][:]

        # 精英保留
        best_idx = max(range(pop_size), key=lambda i: fits[i])
        new_pop = [pop[best_idx][:]]

        while len(new_pop) < pop_size:
            p1, p2 = select(), select()
            # 顺序交叉 OX：保留一段，其余按另一父本顺序补全
            if n > 3:
                a, b = sorted(random.sample(range(n), 2))
                child = [None] * n
                seg = p1[a:b]
                child[a:b] = seg
                fill = [g for g in p2 if g not in seg]
                k = 0
                for i in range(n):
                    if child[i] is None:
                        child[i] = fill[k]
                        k += 1
                # 变异：随机交换两个基因
                if random.random() < mutation_rate:
                    i, j = random.sample(range(n), 2)
                    child[i], child[j] = child[j], child[i]
            else:
                child = p1[:]
            new_pop.append(child)
        pop = new_pop

    best = max(pop, key=fitness)
    return [start] + best


def optimize_order(ids: List[str], dist: DistanceMatrix,
                   start: str) -> Tuple[List[str], str]:
    """
    统一入口：按规模自动选策略。
    返回 (优化后的顺序, 使用的算法名)。
    """
    if not ids:
        return [], "none"
    if start not in ids:
        start = ids[0]
    n = len(ids)
    if n <= EXACT_SOLVER_LIMIT:
        return exact_bitmask_dp(ids, dist, start), "状态压缩DP(精确解)"
    try:
        return genetic_algorithm(ids, dist, start), "遗传算法(近似解)"
    except Exception:
        return nearest_neighbor(ids, dist, start), "最近邻贪心(兜底)"
