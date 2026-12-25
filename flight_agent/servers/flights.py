from flight_agent.servers.base import make_server, pool

server = make_server("flights", 9001, scope="flights:read")


@server.tool()
async def search_flights(origin: str, destination: str) -> list[dict]:
    """Flights that still have seats, soonest first. Use airport codes such as BLR and DEL."""
    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT id AS flight_id, number, origin, destination, fare, seats_left,
                   to_char(departs_at, 'Dy DD Mon HH24:MI') AS departs,
                   to_char(arrives_at, 'Dy DD Mon HH24:MI') AS arrives
            FROM flights
            WHERE origin = %s AND destination = %s
              AND status = 'scheduled' AND seats_left > 0 AND departs_at > now()
            ORDER BY departs_at LIMIT 8
            """,
            (origin.strip().upper(), destination.strip().upper()),
        )
        return await cursor.fetchall()


if __name__ == "__main__":
    server.run(transport="streamable-http")
