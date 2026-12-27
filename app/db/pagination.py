"""Paginate an ordered, one-row-per-record query without loading other pages."""

from sqlalchemy import func


async def page_rows(session, query, page: int, page_size: int):
    count_query = query.with_only_columns(func.count(), maintain_column_froms=True).order_by(None)
    total = int(await session.scalar(count_query) or 0)
    page = max(1, min(page, (total + page_size - 1) // page_size))
    rows = await session.execute(query.limit(page_size).offset((page - 1) * page_size))
    return rows, total, page
