"""LangChain pieces (the optional "langchain" extra). Nothing in the core app imports this package at load time:
providers.build_extractor imports lc.extract only when INVOICE_DESK_EXTRACTOR=langchain."""
