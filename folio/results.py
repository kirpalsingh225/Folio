"""Run-scoped result snapshots and size-aware retrieval; never reexecute actions."""

import copy
import json
from collections import OrderedDict
from secrets import token_urlsafe


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) + 32


class ResultPages:
    def __init__(self, settings):
        self.settings = settings
        self.results = OrderedDict()
        self.cursors = {}
        self.bytes = 0
        self.budget = settings.context_tool_result_tokens

    def save(self, result, **selection):
        ref = token_urlsafe(12)
        stored = copy.deepcopy(result)
        cost = size(stored)
        if cost > self.settings.tool_cache_bytes:
            # Preserve scalar receipts even when details exceed the cache capacity.
            stored = {
                k: v
                for k, v in result.items()
                if k in {"status", "error", "alert_id", "action_id", "count", "holdings", "source", "as_of"}
                and not isinstance(v, (list, dict))
                and size(v) <= self.settings.context_tool_result_tokens // 4
            }
            if "error" in result and "error" not in stored:
                stored["error"] = "Tool failed; error details exceeded cache capacity."
            stored["details_unavailable"] = "Result exceeded the configured cache capacity; do not repeat an action."
            cost = size(stored)
        while self.results and (
            self.bytes + cost > self.settings.tool_cache_bytes or len(self.results) >= self.settings.tool_cache_entries
        ):
            expired, old = self.results.popitem(last=False)
            self.bytes -= size(old)
            self.cursors = {k: v for k, v in self.cursors.items() if v[0] != expired}
        self.results[ref] = stored
        self.bytes += cost
        return self.read(ref, **selection)

    def read(self, result_ref, **selection):
        output = self._read(result_ref, **selection)
        budget = min(self.budget, self.settings.context_tool_result_tokens)
        original = self.results.get(result_ref, {})
        if "error" in original and "error" not in output and "text" not in output:
            output["error"] = "Tool failed; retrieve saved details at path /error."
        if size(output) <= budget:
            return output
        receipt = {
            "result_ref": result_ref,
            "details_deferred": True,
            "hint": "Metadata exceeds the allowance. Use path for bounded text retrieval.",
        }
        # Success/confirmation facts survive even when arbitrary metadata cannot fit.
        if "error" in original:
            receipt["error"] = "Tool failed; retrieve saved error details."
        for key in ("status", "alert_id", "action_id"):
            if key in original and size({**receipt, key: original[key]}) <= budget:
                receipt[key] = original[key]
        return receipt

    def _read(self, result_ref, cursor=None, limit=None, collection=None, fields=None, offset=0, path=None):
        if result_ref not in self.results:
            return {
                "error": "Result reference expired or belongs to another run. Read tools may be called again; never repeat an action just to retrieve its receipt."
            }
        if cursor:
            selected = self.cursors.get(cursor)
            if not selected or selected[0] != result_ref:
                return {"error": "Invalid cursor for this result reference."}
            _, collection, offset, fields, path = selected
        result = self.results[result_ref]
        budget = min(self.budget, self.settings.context_tool_result_tokens)
        limit = min(limit or self.settings.tool_page_size, self.settings.tool_page_max_size)
        if path is not None:
            try:
                if path and not path.startswith("/"):
                    raise ValueError("Use a JSON pointer starting with /")
                value = result
                for key in path[1:].split("/") if path else []:
                    key = key.replace("~1", "/").replace("~0", "~")
                    if isinstance(value, list):
                        if not key.isdecimal():
                            raise ValueError("List positions must be nonnegative integers")
                        value = value[int(key)]
                    else:
                        value = value[key]
            except (KeyError, IndexError, ValueError, TypeError):
                return {"error": "Path does not exist in this result."}
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
            if offset > len(text):
                return {"error": "Text offset is outside this result."}
            output = {
                "result_ref": result_ref,
                "path": path,
                "text": "",
                "offset": offset,
                "total_characters": len(text),
                "has_more": False,
                "next_cursor": None,
            }
            lo, hi = 0, len(text) - offset
            while lo < hi:
                mid = (lo + hi + 1) // 2
                output["text"] = text[offset : offset + mid]
                output["next_cursor"] = "x" * 24
                if size(output) <= budget:
                    lo = mid
                else:
                    hi = mid - 1
            output["text"] = text[offset : offset + lo]
            more = offset + lo < len(text)
            if more and not lo:
                return {"error": "Configured tool-result budget cannot fit text metadata.", "result_ref": result_ref}
            return self.finish(output, result_ref, None, offset + lo, None, path, more)
        collections = {k: len(v) for k, v in result.items() if isinstance(v, list)}
        if collection is not None and collection not in collections:
            return {"error": "Unknown collection.", "result_ref": result_ref, "collections": collections}
        collection = collection or next(iter(collections), None)
        if collection is None:
            output = {**result, "result_ref": result_ref}
            if size(output) <= budget:
                return output
            receipt = {k: v for k, v in result.items() if not isinstance(v, (dict, list)) and size(v) < budget // 4}
            return {
                **receipt,
                "result_ref": result_ref,
                "details_deferred": True,
                "hint": "Use read_tool_result with path (JSON pointer) to retrieve bounded text chunks.",
            }
        rows = result[collection]
        if offset > len(rows):
            return {"error": "Offset is outside this result.", "result_ref": result_ref}
        # Keep aggregate scalar facts; collections have independent continuation.
        output = {k: v for k, v in result.items() if not isinstance(v, list)}
        output.update(
            result_ref=result_ref,
            collection=collection,
            collections=collections,
            total=len(rows),
            offset=offset,
            returned=0,
            has_more=False,
            next_cursor=None,
        )
        output[collection] = []
        if rows:

            def project(row):
                return {k: v for k, v in row.items() if k in fields} if fields and isinstance(row, dict) else row

            bounds = {"first": project(rows[0]), "last": project(rows[-1])}
            if size(bounds) <= budget // 8:
                output["collection_bounds"] = bounds
                output["bounds_scope"] = "entire_selected_collection_in_snapshot_order"
        output["next_cursor"] = "x" * 24  # Reserve the actual cursor's serialized space.
        deferred = []
        removable = sorted(
            (k for k in result if k not in collections and k not in {"status", "alert_id", "action_id"}),
            key=lambda k: size(result[k]),
            reverse=True,
        )
        while size(output) > budget // 2 and removable:
            key = removable.pop(0)
            del output[key]
            deferred.append(key)
            output["deferred_fields"] = deferred
        for row in rows[offset : offset + limit]:
            item = {k: v for k, v in row.items() if k in fields} if fields and isinstance(row, dict) else row
            output[collection].append(item)
            output["returned"] += 1
            if size(output) > budget:
                output[collection].pop()
                output["returned"] -= 1
                break
        if not output["returned"] and offset < len(rows):
            output.update(
                error="An item exceeds the response budget. Select fields or use path for bounded text retrieval.",
                details_deferred=True,
                next_cursor=None,
            )
            return output
        more = offset + output["returned"] < len(rows)
        # Small auxiliary lists retain compatibility, but never displace the selected page.
        for key in collections:
            if key != collection:
                output[key] = result[key]
                if size(output) > budget:
                    del output[key]
        return self.finish(output, result_ref, collection, offset + output["returned"], fields, None, more)

    def finish(self, output, ref, collection, offset, fields, path, more):
        output["has_more"] = more
        output["next_cursor"] = None
        if more:
            position = (ref, collection, offset, fields, path)
            token = next((key for key, value in self.cursors.items() if value == position), None)
            if token is None:
                token = token_urlsafe(18)
                self.cursors[token] = position
            output["next_cursor"] = token
        return output
