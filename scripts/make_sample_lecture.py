# 示例课件生成器（阶段 8 / 文档摄入增强）。
# 职责：现造一份《软件工程导论·第 1 讲》pptx，供演示"学生上传老师课件 → 按页问答"的完整链路。
# 为什么要脚本生成而不是仓库里放二进制：git 存二进制会永久膨胀且不可 diff；
#   脚本可重跑、内容可审阅，与"评测语料用 gen_business_data.py 生成后冻结"同一哲学。
# 内容与门户示例问题（portal CHIPS 后三条）逐字对应：软件危机定义/页码回指/备注考点，
#   改课件内容时要同步改 CHIPS，否则示例问题会"真实不可答"（违反 CHIPS 注释的承诺）。
# 跑法（engine 虚拟环境已含 python-pptx）：
#   cd engine && uv run python ../scripts/make_sample_lecture.py [输出路径]
#   缺省输出 ../var/sample-lecture.pptx（var/ 已 gitignore，属一次性产物不入库）。
from __future__ import annotations

import sys
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches, Pt

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO_ROOT / "var" / "sample-lecture.pptx"

# 课件内容：(页标题, 正文要点列表, 演讲者备注)。备注=老师口头划的重点，
# extract.py 会提出来（"备注：..."），门户第三条示例问题就靠它可答。
SLIDES: list[tuple[str, list[str], str]] = [
    ("软件工程导论 · 第 1 讲",
     ["软件与软件危机", "主讲：王教授（示例虚构人物）", "2026 年秋季学期"],
     "第一节课先讲清楚：这门课不是教写代码，是教把软件当工程做。"),
    ("什么是软件",
     ["软件 = 程序 + 数据 + 文档（三要素，缺一不可）",
      "常见误区：软件就是代码——文档与数据同样是交付物",
      "行业数据：大型项目文档工作量可占总工作量 40%"],
     "考点：三要素的表述要完整，只答'程序'扣一半分。"),
    ("软件危机",
     ["定义：20 世纪 60 年代起，软件复杂度增长超出开发方法所能驾驭的限度，",
      "导致预算超支、进度失控、质量低劣、无法维护的系统性困境",
      "1968 年 NATO 会议首次正式提出 software crisis 一词",
      "三大症状：预算超支 / 进度一再拖延 / 上线后缺陷丛生"],
     "必考：软件危机的年份（1968）与会议名（NATO），简答名词解释常出。"),
    ("危机的根源",
     ["一边是软件复杂度指数上升（硬件能力解放了软件野心）",
      "另一边是开发方法停留在个体手艺（作坊式编码）",
      "出路：把工程化纪律引入软件开发——这就是'软件工程'学科的由来"],
     ""),
    ("软件生命周期（预览）",
     ["需求分析 → 设计 → 实现 → 测试 → 运维",
      "本课程第 2-8 讲逐段展开",
      "大作业要求全程留痕：每个阶段有文档产物"],
     "生命周期各阶段的产物对应关系，期中考试选择题会考。"),
    ("考核方式",
     ["平时作业 30% + 期末闭卷 40% + 大作业 30%",
      "大作业：3-5 人组队，做一个带审批流的校园助手 demo",
      "第 16 周公开答辩，允许参考开源工程实践并如实标注"],
     "大作业评分看三点：功能可演示、过程有文档、答辩护得住。"),
    ("本讲小结",
     ["三句话带走：软件三要素 / 1968 NATO 软件危机 / 工程化是出路",
      "下讲预告：需求工程——功能需求与非功能需求"],
     "小结这三句必背，简答题从这里出。"),
    ("参考资料",
     ["《软件工程（第 8 版）》Sommerville",
      "《人月神话》Brooks",
      "课程讲义将上传至本课程助手，可随时问答复习"],
     ""),
]


def build_deck() -> Presentation:
    """造 8 页课件：标题页 + 内容页；每页备注写进 notes（extract.py 会连备注一起提取）。"""
    prs = Presentation()
    for idx, (title, bullets, notes) in enumerate(SLIDES):
        # 版式 5=仅标题（Title Only）：正文用文本框自由摆放，不被占位符样式绑架
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = title
        box = slide.shapes.add_textbox(Inches(0.8), Inches(1.9), Inches(8.4), Inches(4.5))
        frame = box.text_frame
        frame.word_wrap = True
        for i, bullet in enumerate(bullets):
            para = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            para.text = ("• " if len(bullets) > 1 else "") + bullet
            para.font.size = Pt(18)
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
    return prs


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    build_deck().save(out)
    print(f"示例课件已生成: {out}（{len(SLIDES)} 页，含 4 页演讲者备注考点）")
    print("下一步：打开门户 http://127.0.0.1:8080/portal/ →「我的文档」上传它，")
    print("然后回「对话」页点示例问题：'我上传的课件里\"软件危机\"是怎么定义的？在哪一页？'")


if __name__ == "__main__":
    main()
