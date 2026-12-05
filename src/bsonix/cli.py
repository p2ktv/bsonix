from __future__ import annotations

import argparse
import asyncio
import importlib
import os
import sys
from collections.abc import Sequence
from types import ModuleType

from .client import connect, disconnect
from .document import Document
from .maintenance import sync_indexes, upgrade_stored
from .migrations import Migrations


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bsonix", description="Maintain the indexes and data of bsonix models.")
    parser.add_argument("--uri", default=os.environ.get("BSONIX_URI"), help="MongoDB URI (default: $BSONIX_URI)")
    parser.add_argument("--database", default=os.environ.get("BSONIX_DATABASE"), help="default: $BSONIX_DATABASE")
    commands = parser.add_subparsers(dest="command", required=True)

    indexes = commands.add_parser("indexes", help="compare the declared indexes with the database and fix them")
    indexes.add_argument("target", help="module with the models (`app.models`) or one model (`app.models:Warn`)")
    indexes.add_argument("--apply", action="store_true", help="create and recreate indexes (default: report only)")
    indexes.add_argument("--drop-extra", action="store_true", help="with --apply, also drop undeclared indexes")

    migrate = commands.add_parser("migrate", help="apply pending migrations")
    migrate.add_argument(
        "target", help="the Migrations object: `app.migrations` (attribute `migrations`) or `module:attr`"
    )
    migrate.add_argument("--dry-run", action="store_true", help="list pending migrations only")

    upgrade = commands.add_parser("upgrade", help="rewrite stored documents below their model's Meta.version")
    upgrade.add_argument("target", help="module with the models or one model")
    upgrade.add_argument("--dry-run", action="store_true", help="count outdated documents only")

    args = parser.parse_args(argv)
    if not args.uri or not args.database:
        parser.error("--uri and --database are required (or set BSONIX_URI and BSONIX_DATABASE)")
    try:
        return asyncio.run(_run(args))
    except _TargetError as exc:
        print(f"bsonix: {exc}", file=sys.stderr)
        return 2


class _TargetError(Exception):
    pass


async def _run(args: argparse.Namespace) -> int:
    command: str = args.command
    if command == "migrate":
        migrations = _load_migrations(args.target)
        db = await connect(args.uri, database=args.database, models=[])
        try:
            pending = await migrations.pending(db)
            for migration in pending:
                print(f"{'pending' if args.dry_run else 'applying'} {migration.version}: {migration.name}")
            if not args.dry_run:
                await migrations.apply(db)
            print(f"{len(pending)} migration(s) {'pending' if args.dry_run else 'applied'}")
        finally:
            await disconnect()
        return 0

    models = _load_models(args.target)
    await connect(args.uri, database=args.database, models=models)
    try:
        if command == "indexes":
            return await _indexes(models, apply=args.apply, drop_extra=args.drop_extra)
        for model in models:
            count = await upgrade_stored(model, dry_run=args.dry_run)
            print(f"{model.__name__}: {count} document(s) {'outdated' if args.dry_run else 'upgraded'}")
        return 0
    finally:
        await disconnect()


async def _indexes(models: list[type[Document]], *, apply: bool, drop_extra: bool) -> int:
    drift = False
    for model in models:
        diff = await sync_indexes(model, drop_extra=drop_extra, dry_run=not apply)
        if diff.clean:
            print(f"{model.__name__}: up to date")
            continue
        drift = True
        print(f"{model.__name__}:")
        for line in diff.describe():
            print(f"  {line}")
    # Report-only runs fail on drift, so CI can check that deployed indexes match the code.
    return 1 if drift and not apply else 0


def _import(target: str) -> tuple[ModuleType, str | None]:
    module_name, _, attr = target.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise _TargetError(f"can't import {module_name}: {exc}") from exc
    return module, attr or None


def _load_models(target: str) -> list[type[Document]]:
    module, attr = _import(target)
    if attr is not None:
        model = getattr(module, attr, None)
        if not (isinstance(model, type) and issubclass(model, Document)):
            raise _TargetError(f"{target} is not a Document")
        return [model]
    models = [
        value
        for value in vars(module).values()
        if isinstance(value, type) and issubclass(value, Document) and value.__module__ == module.__name__
    ]
    if not models:
        raise _TargetError(f"{target} defines no Document")
    return models


def _load_migrations(target: str) -> Migrations:
    module, attr = _import(target)
    migrations = getattr(module, attr or "migrations", None)
    if not isinstance(migrations, Migrations):
        raise _TargetError(f"{target} has no Migrations object (expected `{attr or 'migrations'}`)")
    return migrations
