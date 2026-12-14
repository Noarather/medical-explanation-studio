from llm_client import LLMClient,_citation_context
from parent_passages import with_heading
from teaching_prompts import textbook_prompt


def test_exact_heading_and_repeated_item():
    raw="甲物具有结构特点。"
    block="上一段。Ⅰc 类\n甲物\n"+raw
    stem="属于Ic类的是"
    expanded=with_heading(stem,raw,[block])
    assert expanded.startswith("Ⅰc 类")
    question=stem+"\nA.甲物\n正确答案：A"
    assert _citation_context(question,expanded,raw)[0]=="Ⅰc 类 甲物"
    assert with_heading("属于Ib类的是",raw,[block])==raw
    assert with_heading(stem,raw,[block,block])==raw


def test_definition_not_neighbor():
    raw="“反面”指物体的背面。“正面”指物体的前面。"
    assert _citation_context('什么是“正面”',raw,"“反面”指物体的背面。")[0]=="“正面”指物体的前面。"
    assert _citation_context('什么是“侧面”',raw,"“反面”指物体的背面。")[0]=="“反面”指物体的背面。"


def test_broken_table_only_unique_affirmative_prose():
    table="表 2-1 测试\n结构 缓慢 局限 单发多 上端 下端\n异常 变化"
    prompt="结构异常的特点\nA.单发\nB.其他\n正确答案：A"
    selected=[dict(evidenceId="E1",excerpt="结构 缓慢 局限 单发多 上端 下端",supportsOptions=["A"])]
    def cite(*sentences):
        chunks=[dict(text=s,pdf_page=i+1) for i,s in enumerate((table,*sentences))]
        return LLMClient._canonical_evidence(chunks,prompt,selected,"结构异常常单发，见于上端和下端。")[0][0]
    good="结构异常常单发，见于上端和下端。"
    assert cite(good)["pdfPage"]==2
    assert not cite(good)["supportedClues"]
    assert cite(good,good)["pdfPage"]==1
    assert cite("结构异常不是单发，见于上端和下端。")["pdfPage"]==1
    assert cite("结构异常常多发，见于上端和下端。")["pdfPage"]==1


def test_style_without_extra_call():
    for repair in (True,False):
        prompt=textbook_prompt("题干","教材","","[]",wire=True,compact=repair)
        assert "不能把“可”说成“首选”" in prompt and "问分类" in prompt
        assert "不列错项清单" in prompt
