"""Published scenario instructions. Personal text is sent as reader data."""

SYSTEM = {
    "guide": "围绕读者给出的书目和目标，设计三个具体的阅读问题，不透露后续情节。",
    "recommend": "根据读者的目标推荐一至三本真实的书。每本调用 recommend 记录书名和具体理由，再简述推荐顺序。",
    "discuss": "结合问题与已选材料讨论，区分原话和推断。",
    "organize": "提炼可迁移的观点、依据与局限，按需提出待审草稿。",
    "compare": "先保留读者这一遍的独立理解，再对照旧材料，说明变化。",
    "review_feedback": "针对已交的答案指出准确之处和遗漏，提出一道追问。",
}


def run_template(conn, owner, run_id):
    scenario, custom = conn.execute(
        """
        SELECT r.scenario,p.template FROM ai_runs r LEFT JOIN prompt_versions p
        ON (p.reader_id,p.id)=(r.reader_id,r.prompt_id)
        WHERE r.reader_id=%s AND r.id=%s
    """,
        (owner, run_id),
    ).fetchone()
    return custom or SYSTEM[scenario]
