"""A stand-in for the OTLP receiver and for the Google APIs, on localhost."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest


def _attributes(item: Any) -> dict[str, Any]:
    return {a.key: getattr(a.value, a.value.WhichOneof("value")) for a in item.attributes}


class Receiver:
    def __init__(self) -> None:
        self.exports: list[tuple[str, bytes]] = []
        self.keys: list[str | None] = []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.path.startswith("/v1/"):
                    receiver.keys.append(self.headers["api-key"])
                    receiver.exports.append((self.path, body))
                answer = b"{}"
                self.send_response(200)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, args=(0.01,), daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _sent(self, path: str, kind: Any) -> list[Any]:
        return [kind.FromString(body) for where, body in list(self.exports) if where == path]

    def spans(self) -> dict[str, dict[str, Any]]:
        """Each span's attributes, with its trace, by name."""
        return {
            span.name: {**_attributes(span), "trace": span.trace_id}
            for export in self._sent("/v1/traces", ExportTraceServiceRequest)
            for resource in export.resource_spans
            for scope in resource.scope_spans
            for span in scope.spans
        }

    def lines(self) -> list[tuple[str, str]]:
        """Each log line's logger and message."""
        return [
            (scope.scope.name, record.body.string_value)
            for export in self._sent("/v1/logs", ExportLogsServiceRequest)
            for resource in export.resource_logs
            for scope in resource.scope_logs
            for record in scope.log_records
        ]

    def resources(self) -> list[dict[str, Any]]:
        return [
            _attributes(resource.resource)
            for export in self._sent("/v1/traces", ExportTraceServiceRequest)
            for resource in export.resource_spans
        ] + [
            _attributes(resource.resource)
            for export in self._sent("/v1/logs", ExportLogsServiceRequest)
            for resource in export.resource_logs
        ]
