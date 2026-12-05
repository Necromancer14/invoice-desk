"""LangChain pieces (the optional "langchain" extra). Nothing in the core app imports this package at load time:
providers.build_extractor imports lc.extract only when INVOICE_DESK_EXTRACTOR=langchain, and agent.investigate imports
lc.copilot (which also needs the "graph" extra) only when INVOICE_DESK_COPILOT_STACK=langchain."""
