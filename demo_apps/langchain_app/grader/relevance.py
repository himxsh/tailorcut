"""Corrective-RAG style document grader: keep a retrieved document only if it is relevant."""

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate
from langchain_openai import ChatOpenAI

from grader import llm as llm_mod


def is_relevant(question: str, document: str) -> bool:
    llm = ChatOpenAI(model=llm_mod.MODEL, temperature=0, max_retries=4)
    prompt = PromptTemplate(
        template=(
            "You are grading whether a retrieved document is relevant to a user question.\n"
            "Answer yes or no only.\n\nDocument: {context}\n\nQuestion: {question}"
        ),
        input_variables=["context", "question"],
    )
    chain = prompt | llm | StrOutputParser()
    response = chain.invoke({"question": question, "context": document})
    return response.strip().lower().startswith("yes")
