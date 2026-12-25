from flight_agent.servers.base import make_server, pool

server = make_server("rules", 9003, scope="rules:read")


@server.tool()
async def search_rules(question: str) -> list[dict]:
    """Search the written rules on cancelled flights and refunds. Returns the closest ones."""
    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT title, body, source FROM rules,
                   to_tsquery('english', array_to_string(
                     tsvector_to_array(to_tsvector('english', %s)), ' | ')) AS words
            WHERE search @@ words ORDER BY ts_rank(search, words) DESC LIMIT 3
            """,
            (question,),
        )
        return await cursor.fetchall()


if __name__ == "__main__":
    server.run(transport="streamable-http")
