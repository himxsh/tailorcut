"""The same grader on ChatAnthropic: Tailorcut's runner does not patch the Anthropic SDK (test 4 check)."""

from langchain_anthropic import ChatAnthropic
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import PromptTemplate


def is_relevant_claude(question: str, document: str) -> bool:
    llm = ChatAnthropic(model="claude-haiku-4-5", temperature=0)
    prompt = PromptTemplate(
        template="Is the document relevant to the question? Answer yes or no only.\n\nDocument: {context}\n\nQuestion: {question}",
        input_variables=["context", "question"],
    )
    chain = prompt | llm | StrOutputParser()
    response = chain.invoke({"question": question, "context": document})
    return response.strip().lower().startswith("yes")
