import unittest

from loopkite_ai import Call, Reply
from loopkite_core import Agent, Tool, fields
from loopkite_rag import KnowledgeBase
from loopkite_tools.library import tool_ranker


class DiscoveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_vector_match_does_not_bypass_approval(self):
        offered = []

        class Script:
            async def complete(self, messages, tools, *, on_text=None):
                offered.append({item["name"] for item in tools})
                if len(offered) == 1:
                    return Reply(calls=(Call("1", "search_tools", {"query": "归档"}),))
                if len(offered) == 2:
                    return Reply(calls=(Call("2", "archive", {}),))
                return Reply(messages[-1].text)

        async def archive():
            return "must not run"

        tools = [
            Tool("archive", "store documents", fields(), archive, deferred=True, approval=True)
        ]
        index = KnowledgeBase(embed=lambda items: [[1, 2] for _ in items])
        agent = Agent(Script(), tools=tools, rank_tools=tool_ranker(index, tools))
        self.assertIn("permission denied", await agent.run("save"))
        self.assertEqual(offered[0], {"search_tools"})
        self.assertIn("archive", offered[1])
