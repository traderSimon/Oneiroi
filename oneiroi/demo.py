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
