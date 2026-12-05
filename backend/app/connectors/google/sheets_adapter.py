from typing import Any, Optional

from app.connectors.google._http import google_api_request_async, google_api_request_sync


SHEETS_BASE_URL = "https://sheets.googleapis.com/v4/spreadsheets"


def _normalize_rows(headers: Optional[list[str]], rows: Optional[list[Any]]) -> list[list[Any]]:
    values: list[list[Any]] = []
    if headers:
        values.append([str(h) for h in headers])
    for row in rows or []:
        if isinstance(row, list):
            values.append(["" if v is None else v for v in row])
        elif isinstance(row, dict):
            if headers:
                values.append([row.get(h, "") for h in headers])
            else:
                values.append(list(row.values()))
        else:
            values.append([str(row)])
    return values


async def create_spreadsheet_async(
    access_token: str,
    *,
    title: str,
    headers: Optional[list[str]] = None,
    rows: Optional[list[Any]] = None,
) -> dict[str, Any]:
    created = await google_api_request_async(
        "POST",
        SHEETS_BASE_URL,
        access_token=access_token,
        json_body={"properties": {"title": title}},
    )
    sheet_id = created["spreadsheetId"]
    web_url = created.get("spreadsheetUrl") or f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"

    effective_headers = list(headers or [])
    if not effective_headers and rows and isinstance(rows[0], dict):
        effective_headers = list(rows[0].keys())

    values = _normalize_rows(effective_headers, rows)
    written_rows = 0
    if values:
        await update_range_async(access_token, spreadsheet_id=sheet_id, range="A1", values=values)
        written_rows = len(values)

    return {
        "spreadsheet_id": sheet_id,
        "title": created.get("properties", {}).get("title", title),
        "spreadsheet_url": web_url,
        "web_view_link": web_url,
        "written_rows": written_rows,
    }


def create_spreadsheet_sync(
    access_token: str,
    *,
    title: str,
    headers: Optional[list[str]] = None,
    rows: Optional[list[Any]] = None,
) -> dict[str, Any]:
    created = google_api_request_sync(
        "POST",
        SHEETS_BASE_URL,
        access_token=access_token,
        json_body={"properties": {"title": title}},
    )
    sheet_id = created["spreadsheetId"]
    web_url = created.get("spreadsheetUrl") or f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"

    effective_headers = list(headers or [])
    if not effective_headers and rows and isinstance(rows[0], dict):
        effective_headers = list(rows[0].keys())

    values = _normalize_rows(effective_headers, rows)
    written_rows = 0
    if values:
        update_range_sync(access_token, spreadsheet_id=sheet_id, range="A1", values=values)
        written_rows = len(values)

    return {
        "spreadsheet_id": sheet_id,
        "title": created.get("properties", {}).get("title", title),
        "spreadsheet_url": web_url,
        "web_view_link": web_url,
        "written_rows": written_rows,
    }


async def read_range_async(
    access_token: str, *, spreadsheet_id: str, range: str = "A1:Z100"
) -> dict[str, Any]:
    meta = await google_api_request_async(
        "GET",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}",
        access_token=access_token,
        params={"fields": "spreadsheetId,properties.title,spreadsheetUrl"},
    )
    data = await google_api_request_async(
        "GET",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}/values/{range}",
        access_token=access_token,
    )
    values = data.get("values", [])
    return {
        "spreadsheet_id": spreadsheet_id,
        "title": meta.get("properties", {}).get("title", spreadsheet_id),
        "range": data.get("range", range),
        "values": values,
        "row_count": len(values),
        "web_view_link": meta.get("spreadsheetUrl") or f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


def read_range_sync(
    access_token: str, *, spreadsheet_id: str, range: str = "A1:Z100"
) -> dict[str, Any]:
    meta = google_api_request_sync(
        "GET",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}",
        access_token=access_token,
        params={"fields": "spreadsheetId,properties.title,spreadsheetUrl"},
    )
    data = google_api_request_sync(
        "GET",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}/values/{range}",
        access_token=access_token,
    )
    values = data.get("values", [])
    return {
        "spreadsheet_id": spreadsheet_id,
        "title": meta.get("properties", {}).get("title", spreadsheet_id),
        "range": data.get("range", range),
        "values": values,
        "row_count": len(values),
        "web_view_link": meta.get("spreadsheetUrl") or f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


async def append_rows_async(
    access_token: str, *, spreadsheet_id: str, range: str = "A1", rows: list[Any]
) -> dict[str, Any]:
    values = _normalize_rows(None, rows)
    data = await google_api_request_async(
        "POST",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}/values/{range}:append",
        access_token=access_token,
        params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
        json_body={"values": values},
    )
    return {
        "spreadsheet_id": spreadsheet_id,
        "updated_range": data.get("updates", {}).get("updatedRange", range),
        "updated_rows": data.get("updates", {}).get("updatedRows", len(values)),
        "web_view_link": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


def append_rows_sync(
    access_token: str, *, spreadsheet_id: str, range: str = "A1", rows: list[Any]
) -> dict[str, Any]:
    values = _normalize_rows(None, rows)
    data = google_api_request_sync(
        "POST",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}/values/{range}:append",
        access_token=access_token,
        params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
        json_body={"values": values},
    )
    return {
        "spreadsheet_id": spreadsheet_id,
        "updated_range": data.get("updates", {}).get("updatedRange", range),
        "updated_rows": data.get("updates", {}).get("updatedRows", len(values)),
        "web_view_link": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


async def update_range_async(
    access_token: str, *, spreadsheet_id: str, range: str, values: list[list[Any]]
) -> dict[str, Any]:
    data = await google_api_request_async(
        "PUT",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}/values/{range}",
        access_token=access_token,
        params={"valueInputOption": "USER_ENTERED"},
        json_body={"values": values},
    )
    return {
        "spreadsheet_id": spreadsheet_id,
        "updated_range": data.get("updatedRange", range),
        "updated_rows": data.get("updatedRows", len(values)),
        "web_view_link": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }


def update_range_sync(
    access_token: str, *, spreadsheet_id: str, range: str, values: list[list[Any]]
) -> dict[str, Any]:
    data = google_api_request_sync(
        "PUT",
        f"{SHEETS_BASE_URL}/{spreadsheet_id}/values/{range}",
        access_token=access_token,
        params={"valueInputOption": "USER_ENTERED"},
        json_body={"values": values},
    )
    return {
        "spreadsheet_id": spreadsheet_id,
        "updated_range": data.get("updatedRange", range),
        "updated_rows": data.get("updatedRows", len(values)),
        "web_view_link": f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
    }
