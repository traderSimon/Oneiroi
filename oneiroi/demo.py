"""Fictional examples. No network calls and no fabricated live results."""
from board import apply, check, message, now


def seed(topics):
    def topic(title, goal, summary, reviewers, tasks, depends=None):
        t = apply(topics, dict(action="open", actor="pm", title=title, goal=goal, summary=summary,
                               reviewers=reviewers, tasks=[dict(owner=person, title=title) for person, title in tasks],
                               depends=depends or []))
        t["sample"] = True
        return t

    def act(op, actor, **data):
        apply(topics, dict(action=op, actor=actor, id=t["id"], version=1, **data))

    t = topic("日志里保留哪些订单信息", "客服要能追溯异常订单，同时避免日志记录个人信息。",
              "日志仅保留订单号、请求编号和状态码。", ["dev"],
              [("dev", "为回调日志增加字段白名单")])
    act("review", "dev", verdict="agree", reason="订单号已经能关联交易，手机号可以移除。")
    act("publish", "pm", conclusion=t["summary"], impact="支付、履约和客服查询日志。", revisit="日志接入第三方分析服务前重新评审。")
    act("complete", "dev", task="v1-1", evidence="示例验证记录 · 10 条测试日志均未出现手机号或收件地址。")

    t = topic("统一订单事件编号", "支付和履约要能识别同一笔交易的多次通知。",
              "用商户号与交易流水号组合标识一笔支付，重试沿用原编号。", ["arch", "dev"],
              [("arch", "在接口约定中定义事件标识"), ("dev", "通知消费者更新消息字段")])
    act("review", "arch", verdict="agree", reason="两个商户可能使用相同流水号，必须隔离。")
    act("review", "dev", verdict="agree", reason="现有回调里能读到两个字段。")
    act("publish", "pm", conclusion=t["summary"], impact="支付网关与履约服务都要使用组合键。", revisit="一个流水号可以分多次履约，或新增支付渠道缺少商户号时复核。")
    act("complete", "arch", task="v1-1", evidence="示例接口约定 · merchant_id + transaction_id，两个字段均不可为空。")

    t = topic("如何避免支付回调重复发货", "支付渠道可能重复发送成功通知。我们需要保证同一笔支付只触发一次发货，同时允许失败重试。",
              "在支付入口缓存已处理的事件，24 小时内收到相同编号就直接返回成功。先不改履约服务。",
              ["arch", "dev", "qa"], [("arch","明确防重逻辑放在哪一层"), ("dev","实现重复通知的安全处理"), ("qa","验证并发、超时和跨天重试")], [t["id"]])
    t["walkthrough"] = True
    act("review", "dev", verdict="agree", reason="入口已有缓存，改动只涉及回调处理。按商户号和交易流水号设键，能先挡住短时间内的重复通知。")
    message(t, "qa", "渠道会在第二天补发。缓存过期后，同一笔订单还会再创建发货单吗？", "dev")
    act("review", "arch", verdict="change", reason="缓存过期或丢失后仍可能重复发货。建议把唯一约束放到履约单上。入口缓存可以减压，但不能单独保证正确性。")
    act("review", "qa", verdict="change", reason="需要覆盖两个反例：并发通知同时到达，以及写入成功后响应超时。请补上可重复验证的验收条件。")
    t["minutes"] = dict(conclusion="缓存只能降低流量，无法保证只发一次。建议在创建履约单时做持久化去重。",
                        impact="支付入口、履约写入和异常重试。", revisit="一笔支付拆成多张发货单时，需重新设计唯一键。")
    message(t, "pm", t["minutes"]["conclusion"], kind="minutes")


def walkthrough(topics, t):
    check(t.get("walkthrough") and t["version"] == 1 and not t["job"] and t["status"] == "review",
          "仅适用于首轮示例")
    apply(topics, dict(action="revise", actor="pm", id=t["id"], version=1, tasks=t["tasks"],
                       reviewers=t["reviewers"], summary="履约单以商户号和交易流水号建立唯一约束，重复请求返回已有单号。入口缓存只用于减压。"))
    for actor, reason in (("dev", "唯一键冲突时读回已有单，不重新发货。"),
                          ("arch", "唯一约束与履约单写入在同一事务内，去重边界与业务一致。"),
                          ("qa", "验收条件明确。覆盖并发、超时重试和过期补发，三种情况都只能生成一张履约单。")):
        apply(topics, dict(action="review", actor=actor, id=t["id"], version=2, verdict="agree", reason=reason))
    t["minutes"] = dict(conclusion=t["summary"], impact="履约服务新增唯一约束。支付网关继续传递组合编号，测试补充三组重试场景。",
                        revisit="支持分批发货前复核唯一键的粒度。")
    t["drafts"].append(dict(author="pm", source="示例会议 v2", version=2, body=t["summary"], at=now()))
    message(t, "pm", "示例复核完成。三个领域均已同意，待发布后执行。", kind="minutes")


BACKTEST = """交付一个离线、可重放的双仓库量化回测样例，仅用 Python 标准库和合成数据，无账户、无联网、无下单。请自主定技术方案并组织实现与验收。
r1 的 engine.run(bars, fee_bps=10) 以 1000 初始权益逐日计算。bars 为字典列表。day 为严格递增的正整数，close 为正有限数。第一日空仓。若今日收盘严格高于昨日收盘，则今日收盘后全仓持有，反之空仓。当天只能用昨日仓位获得当日收益，换仓按当日涨跌后权益扣单边费率 fee_bps/10000，不强制平仓。输出列表，每项固定 day、equity、position（换仓后 0/1）和 fee，金额保留计算精度。
r2 的 report.summarize(points) 消费上述列表，返回 total_return（末值/首值-1）和 max_drawdown（峰谷跌幅正值），不依赖 r1 源码。两端对空输入、乱序或重复日、非正或非有限价格或权益抛 ValueError。各仓自有测试可独立运行，联合验收需真实接通两端，验证交易费用、没有未来数据、最大回撤和重复运行一致。fixtures/prices.json 已有合成样例。
可并行做两个独立实现，再做依赖两者的联合复测。只交本地分支与可重复运行的命令、结果，不要提交主分支。只使用必要的成员，开发完成后请用独立的联合测试核对两仓实际提交。"""


def backtest(home):
    """Create fresh local fixtures only. No grant, team, model call or remote is created here."""
    import json
    from pathlib import Path
    import shutil
    import tempfile
    from branches import git

    folder = None
    repositories = []
    try:
        samples = Path(home).resolve() / "samples"
        samples.mkdir(exist_ok=True, mode=0o700)
        check(samples.is_dir() and samples.resolve() == samples, "样例目录已变化")
        folder = Path(tempfile.mkdtemp(prefix="backtest-", dir=samples))
        prices = [dict(day=i, close=n) for i, n in enumerate([10, 12, 9, 11, 11, 14, 8, 11], 1)]
        for name, module, signature, description in (
            ("market-engine", "engine", "run(bars, fee_bps=10)", "输出逐日权益序列"),
            ("risk-report", "report", "summarize(points)", "基于权益序列计算收益和最大回撤"),
        ):
            path = folder / name
            path.mkdir()
            git(path, "init", "-q", "--template=")
            git(path, "symbolic-ref", "HEAD", "refs/heads/main")
            (path / "README.md").write_text(
                f"# {name}\n\n{description}。仅用合成数据和 Python 3.10+ 标准库。\n"
                "在仓库根目录执行 `python3 -m unittest discover -v`。\n", encoding="utf-8")
            (path / (module + ".py")).write_text(f"def {signature}:\n    raise NotImplementedError\n",
                                                encoding="utf-8")
            (path / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
            (path / "tests").mkdir()
            (path / "tests" / "__init__.py").touch()
            (path / "fixtures").mkdir()
            (path / "fixtures" / "prices.json").write_text(json.dumps(prices) + "\n", encoding="utf-8")
            git(path, "add", "--", "README.md", module + ".py", "tests/__init__.py",
                "fixtures/prices.json", ".gitignore")
            git(path, "commit", "-qm", "Oneiroi · offline backtest starter")
            repositories.append(str(path))
    except (OSError, ValueError) as exc:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
        raise ValueError("未能准备本地样例，请检查 Git 和数据目录写入权限") from exc
    return dict(title="潮汐 · 双仓回测", brief=BACKTEST, repos=repositories)
