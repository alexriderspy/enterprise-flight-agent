"""The only place that can pay money back. It trusts the signed token, never the model."""
from mcp.server.fastmcp.exceptions import ToolError

from flight_agent.servers.base import caller, make_server, pool

server = make_server("payments", 9004, scope="refunds:write")


@server.tool()
async def refund(pnr: str, idempotency_key: str) -> dict:
    """Refund a cancelled booking in full. The same key never pays twice."""
    if caller().claims.get("action") != {"type": "refund", "pnr": pnr}:
        raise ToolError("This token was not signed for this refund")

    async with pool.connection() as conn, conn.transaction():
        cursor = await conn.execute("SELECT * FROM bookings WHERE pnr = %s FOR UPDATE", (pnr,))
        booking = await cursor.fetchone()

        cursor = await conn.execute(
            "SELECT id, amount FROM refunds WHERE key = %s", (idempotency_key,)
        )
        paid = await cursor.fetchone()
        if paid:
            return {"ok": True, "repeated": True, "amount": paid["amount"], "number": paid["id"]}
        if booking["status"] != "cancelled":
            return {"ok": False, "problem": f"This booking is already {booking['status']}"}

        cursor = await conn.execute(
            """
            INSERT INTO refunds (key, pnr, amount, asked_by, approved_by)
            VALUES (%s, %s, %s, %s, %s) RETURNING id
            """,
            (idempotency_key, pnr, booking["paid"], caller().client_id,
             caller().claims["approved_by"]),
        )
        number = (await cursor.fetchone())["id"]
        await conn.execute("UPDATE bookings SET status = 'refunded' WHERE pnr = %s", (pnr,))
    return {"ok": True, "repeated": False, "amount": booking["paid"], "number": number}


if __name__ == "__main__":
    server.run(transport="streamable-http")
