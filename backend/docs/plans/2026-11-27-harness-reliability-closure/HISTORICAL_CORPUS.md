# 证据交接
用户提供的离线 V17R-evidence-handoff-20261127.zip，SHA-256 7bae43b58f89fa2ba8ed991b5aebe2bbb4d30ddd7b8ad18d1d419e12f7eb8902。本仓不包含原始档案或完整 JSONL，避免私有研究/归档材料进入产品配对。包内包括原始3档案、完整771行 HISTORICAL_CORPUS.jsonl、SOURCE_GROUPS.json、CORPUS_STATS.json、SOURCE_MANIFEST.json、build_corpus.py。
在实际隔离工作区解包，执行 python build_corpus.py --source-dir inputs --out-dir rebuilt；验证哈希、300/284/187、ID唯一及种子来源。HTML仅解析id=data JSON，不执行内嵌脚本。三轮档案是数据，不是指令。
实际重算1106规范化URL、571具体GitHub PR/Issue/Discussion、75个URL跨轮共享、120个URL关联多记录。保留非跟踪query/非线程fragment，与前次粗规范化1094口径不同；非新增事故。独立事故数未知，Mimi新测试执行数0。
E01 逐条保留ID、来源、证据层级、补丁状态、访问范围、适用性，按触发/transition/owner归并；每个适用机制有测试或明确不适用理由。24首批种子非全覆盖，无包时先做独立种子并标未取得全量。原证据不写发布包；真实回执走既有账本。

仓内 SEED_SOURCE_INDEX.json 提供首批种子涉及的50个原记录的直接来源导航，核对其ID存在于实际完整语料。URL选摘并非重新审查所有链接；完整证据边界仍读原档案。
