from mcp.server.fastmcp.exceptions import ToolError

from flight_agent.servers.base import caller, make_server, pool

server = make_server("bookings", 9002, scope="bookings:read")


@server.tool()
async def my_bookings() -> list[dict]:
    """The bookings of the passenger who is chatting, with flight, status and price paid."""
    async with pool.connection() as conn:
        cursor = await conn.execute(
            """
            SELECT b.pnr, b.status, b.paid, f.number, f.origin, f.destination,
                   to_char(f.departs_at, 'Dy DD Mon HH24:MI') AS departs
            FROM bookings b JOIN flights f ON f.id = b.flight_id
            WHERE b.passenger = %s
            """,
            (caller().client_id,),
        )
        return await cursor.fetchall()


@server.tool()
async def rebook(pnr: str, flight_id: int, idempotency_key: str) -> dict:
    """Move a cancelled booking to another flight. The same key never takes a second seat."""
    if "bookings:write" not in caller().scopes:
        raise ToolError("This token can only read bookings")
    if caller().claims.get("action") != {"type": "rebook", "pnr": pnr, "flight_id": flight_id}:
        raise ToolError("This token was not signed for this change")

    async with pool.connection() as conn, conn.transaction():
        cursor = await conn.execute("SELECT * FROM bookings WHERE pnr = %s FOR UPDATE", (pnr,))
        booking = await cursor.fetchone()
        if booking["last_key"] == idempotency_key:
            return {"ok": True, "repeated": True}
        if booking["status"] != "cancelled":
            return {"ok": False, "problem": f"This booking is already {booking['status']}"}

        cursor = await conn.execute(
            """
            UPDATE flights SET seats_left = seats_left - 1
            WHERE id = %s AND seats_left > 0 AND status = 'scheduled' AND departs_at > now()
            RETURNING number
            """,
            (flight_id,),
        )
        if await cursor.fetchone() is None:
            return {"ok": False, "problem": "That flight has left, or its last seat was just taken"}

        await conn.execute(
            "UPDATE bookings SET flight_id = %s, status = 'confirmed', last_key = %s "
            "WHERE pnr = %s",
            (flight_id, idempotency_key, pnr),
        )
    return {"ok": True, "repeated": False}


if __name__ == "__main__":
    server.run(transport="streamable-http")
