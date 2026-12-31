"""A REST catalog on this machine, over a SQLite catalog, which fails on demand.

``fail(method, table, how)`` breaks the next such request: ``how`` is a status
code, "cut" to drop the connection before anything is done, or "cut-after" to
drop it once the request has taken effect, as when a commit's answer is lost.
"""

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

from pyiceberg.catalog.sql import IcebergTables, SqlCatalog
from pyiceberg.exceptions import (
    CommitFailedException,
    NamespaceAlreadyExistsError,
    NoSuchTableError,
    TableAlreadyExistsError,
)
from pyiceberg.table import CommitTableRequest, StagedTable
from pyiceberg.partitioning import PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.table.sorting import SortOrder
from sqlalchemy import update
from sqlalchemy.orm import Session


class RestFake:
    def __init__(self, folder):
        folder.mkdir(parents=True, exist_ok=True)
        self.catalog = SqlCatalog(
            "rest",
            uri=f"sqlite:///{folder}/rest.db",
            warehouse=folder.as_uri(),
        )
        self.faults = []
        # The list of routes the config answers with, None to send none.
        self.endpoints = None
        self.log = []
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def send(self, value, status=200):
                body = b"" if value is None else json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                self.close_connection = True

            def refuse(self, status, kind):
                error = {"message": kind, "type": kind, "code": status}
                self.send({"error": error}, status)

            def cut(self):
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)

            def handle_one(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                path = [unquote(p) for p in self.path.split("?")[0].split("/")[2:]]
                with fake.lock:
                    fake.log.append((self.command, "/".join(path)))
                    fault = fake.take(self.command, path)
                    if fault == "cut":
                        return self.cut()
                    if isinstance(fault, int):
                        return self.refuse(fault, "Injected")
                    try:
                        answer = fake.answer(self.command, path, body)
                    except NoSuchTableError:
                        return self.refuse(404, "NoSuchTableException")
                    except (CommitFailedException, TableAlreadyExistsError):
                        return self.refuse(409, "CommitFailedException")
                    if fault == "cut-after":
                        return self.cut()
                if answer == 409:
                    return self.refuse(409, "AlreadyExistsException")
                if answer == 404:
                    return self.refuse(404, "NoSuchTableException")
                self.send(answer, 204 if answer is None else 200)

            do_GET = do_HEAD = do_POST = do_DELETE = handle_one

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def fail(self, method, table, how, times=1):
        self.faults.append([method, table, how, times])

    def take(self, method, path):
        for fault in self.faults:
            wanted, table, how, _ = fault
            named = path[-1] if path else ""
            if wanted == method and named == table:
                fault[3] -= 1
                if not fault[3]:
                    self.faults.remove(fault)
                return how
        return None

    def table(self, table):
        return {
            "metadata-location": table.metadata_location,
            "metadata": json.loads(table.metadata.model_dump_json(by_alias=True)),
            "config": {},
        }

    def transaction(self, changes):
        """All tables or none, as a server with transactions/commit does."""
        catalog, staged = self.catalog, []
        for change in changes:
            request = CommitTableRequest.model_validate(change)
            name = tuple(request.identifier.namespace.root) + (
                request.identifier.name,
            )
            current = catalog.load_table(name)
            requirements = request.requirements
            if not current.metadata.snapshots:
                # Polaris accepts an assertion on a ref of an empty table,
                # which PyIceberg's own check refuses.
                requirements = [
                    r for r in requirements if getattr(r, "ref", "main") == "main"
                ]
            new = catalog._update_and_stage_table(
                current, name, requirements, request.updates
            )
            staged.append((name, current, new))
        for name, current, new in staged:
            catalog._write_metadata(new.metadata, new.io, new.metadata_location)
        with Session(catalog.engine) as session:
            for name, current, new in staged:
                rows = IcebergTables
                session.execute(
                    update(rows)
                    .where(
                        rows.table_namespace == name[0],
                        rows.table_name == name[1],
                        rows.metadata_location == current.metadata_location,
                    )
                    .values(metadata_location=new.metadata_location)
                )
            session.commit()
        return None

    def answer(self, method, path, body):
        catalog = self.catalog
        if path == ["config"]:
            listed = {} if self.endpoints is None else {"endpoints": self.endpoints}
            return {"defaults": {}, "overrides": {}, **listed}
        if path == ["transactions", "commit"]:
            return self.transaction(json.loads(body)["table-changes"])
        if path == ["namespaces"]:
            if method == "POST":
                name = json.loads(body)["namespace"]
                try:
                    catalog.create_namespace(tuple(name))
                except NamespaceAlreadyExistsError:
                    return 409
                return {"namespace": name, "properties": {}}
            return {"namespaces": [list(n) for n in catalog.list_namespaces()]}
        namespace = path[1]
        exists = (namespace,) in catalog.list_namespaces()
        if len(path) == 2:
            if not exists:
                return 404
            return None if method == "HEAD" else {"namespace": [namespace], "properties": {}}
        if path[2] != "tables":
            return 404
        if len(path) == 3:
            if method == "GET":
                found = catalog.list_tables(namespace)
                return {"identifiers": [{"namespace": [namespace], "name": t[-1]} for t in found]}
            request = json.loads(body)
            name = (namespace, request["name"])
            if catalog.table_exists(name):
                raise TableAlreadyExistsError(request["name"])
            staged = catalog.create_table_transaction(
                name,
                Schema.model_validate(request["schema"]),
                location=request.get("location"),
                partition_spec=PartitionSpec.model_validate(
                    request.get("partition-spec") or {"fields": []}
                ),
                sort_order=SortOrder.model_validate(
                    request.get("write-order") or {"order-id": 0, "fields": []}
                ),
                properties=request.get("properties") or {},
            )
            if not request.get("stage-create"):
                staged.commit_transaction()
                return self.table(catalog.load_table(name))
            return self.table(staged._table)
        name = (namespace, path[3])
        if method == "HEAD":
            return None if catalog.table_exists(name) else 404
        if method == "GET":
            return self.table(catalog.load_table(name))
        request = CommitTableRequest.model_validate_json(body)
        requirements = request.requirements
        if catalog.table_exists(name) and not catalog.load_table(name).snapshots():
            requirements = [
                r for r in requirements if getattr(r, "ref", "main") == "main"
            ]
        target = StagedTable(name, None, "", None, catalog) if not catalog.table_exists(name) else catalog.load_table(name)
        answer = catalog.commit_table(target, requirements, request.updates)
        return {
            "metadata-location": answer.metadata_location,
            "metadata": json.loads(answer.metadata.model_dump_json(by_alias=True)),
        }
