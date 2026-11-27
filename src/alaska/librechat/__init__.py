"""The one place that knows LibreChat's internals (Mongo schema, memory writes).

Shared by the digest job and space-mcp. Depends on pymongo + tiktoken.
"""
