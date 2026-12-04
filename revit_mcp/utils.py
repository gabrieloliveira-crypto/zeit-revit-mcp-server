# -*- coding: utf-8 -*-
from pyrevit import DB
import traceback
import logging

logger = logging.getLogger(__name__)


class _FailureSwallower(DB.IFailuresPreprocessor):
    """Resolve Revit failures during a transaction without ever showing a modal
    dialog. Warnings are deleted (the operation proceeds); if any error-severity
    failure is present, the transaction is rolled back. Either way the headless
    Routes server keeps running instead of hanging on a dialog."""

    # ZEIT PATCH 2026-12-04: guarda as falhas que causaram o rollback, para a
    # rota devolver erro em vez de "success" (rollback silencioso).
    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, failuresAccessor):
        try:
            # Delete all warnings so they don't block (operation continues).
            failuresAccessor.DeleteAllWarnings()
            # If any genuine errors remain, roll back rather than go modal.
            rollback = False
            for f in failuresAccessor.GetFailureMessages():
                if f.GetSeverity() == DB.FailureSeverity.Error:
                    rollback = True
                    self._record(f)
            if rollback:
                return DB.FailureProcessingResult.ProceedWithRollBack
        except Exception:
            pass
        return DB.FailureProcessingResult.Continue

    def _record(self, failure):
        """Best-effort: description and failing element ids of one failure."""
        item = {"description": "", "element_ids": []}
        try:
            item["description"] = failure.GetDescriptionText()
        except Exception:
            pass
        try:
            for eid in failure.GetFailingElementIds():
                value = getattr(eid, "Value", None)
                if value is None:
                    value = getattr(eid, "IntegerValue", None)
                item["element_ids"].append(int(value))
        except Exception:
            pass
        self.errors.append(item)


def suppress_warnings(transaction):
    """Configure a transaction so Revit failures never block on a modal dialog.

    Essential for unattended/headless operation: without this, a routine Revit
    warning (e.g. overlapping walls) OR an error (e.g. "Can't cut instance out
    of Wall") pops a modal dialog that blocks the Routes server indefinitely —
    every later request then times out until a human clicks the dialog.

    Warnings are auto-deleted (operation proceeds); errors roll the transaction
    back cleanly. Call right after transaction.Start(). Best-effort — never raises.

    Returns the failure preprocessor (its ``errors`` list tells what caused a
    rollback), or None if it could not be installed.
    """
    try:
        swallower = _FailureSwallower()
        opts = transaction.GetFailureHandlingOptions()
        opts.SetForcedModalHandling(False)
        opts.SetClearAfterRollback(True)
        opts.SetFailuresPreprocessor(swallower)
        transaction.SetFailureHandlingOptions(opts)
        return swallower
    except Exception:
        return None


class RollbackError(Exception):
    """ZEIT PATCH 2026-12-04: o Revit recusou o commit e desfez a transacao."""


def _ascii(text):
    """Texto sem acento, para a mensagem de erro atravessar o transporte."""
    try:
        import unicodedata
        text = unicodedata.normalize("NFKD", unicode(text))  # noqa: F821 (IronPython 2)
        return "".join(c for c in text if ord(c) < 128)
    except Exception:
        try:
            return "".join(c for c in text if ord(c) < 128)
        except Exception:
            return ""


def commit_checked(transaction, swallower=None):
    """Commit que nao mente: levanta RollbackError se o Revit desfez a transacao.

    ZEIT PATCH 2026-12-04. Usar no lugar de transaction.Commit(), passando o
    retorno de suppress_warnings(). Sem isto, uma falha de severidade Error faz
    rollback e a rota ainda responde "success".
    """
    status = transaction.Commit()
    failures = list(getattr(swallower, "errors", None) or [])
    if status == DB.TransactionStatus.Committed and not failures:
        return status
    parts = []
    for item in failures:
        ids = ", ".join(str(i) for i in item.get("element_ids", []))
        parts.append(
            "{} (ids: {})".format(_ascii(item.get("description", "")), ids or "-")
        )
    raise RollbackError(
        "ROLLBACK: o Revit recusou o commit e desfez TUDO desta chamada; nada "
        "foi gravado no modelo. Status: {}. Falhas: {}".format(
            status, " | ".join(parts) or "nao informadas"
        )
    )


def normalize_string(text):
    """Safely normalize string values to ASCII-safe output."""
    if text is None:
        return "Unnamed"
    try:
        return str(text).strip().encode('ascii', 'replace').decode('ascii')
    except Exception:
        return "Unnamed"


def sanitize_string(text):
    """Sanitize a string to be ASCII-safe for JSON serialization."""
    if text is None:
        return "Unnamed"
    try:
        return str(text).encode('ascii', 'replace').decode('ascii')
    except Exception:
        return "Unnamed"


def get_element_name(element):
    """
    Get the name of a Revit element.
    Useful for both FamilySymbol and other elements.
    Returns ASCII-safe string for JSON serialization.
    """
    try:
        name = element.Name
    except AttributeError:
        name = DB.Element.Name.__get__(element)
    return sanitize_string(name)


def get_element_id_value(element_or_id):
    """
    Extract an integer element ID from an Element or ElementId.
    Accepts both a full Revit Element and a raw ElementId (duck typing).
    Compatible with Revit 2024, 2025, 2026, and 2027.
    Returns a plain Python int for JSON serialization.
    Raises ValueError if the ID cannot be extracted or input is None.
    """
    if element_or_id is None:
        raise ValueError("Cannot extract ElementId from None")
    try:
        eid = element_or_id.Id if hasattr(element_or_id, "Id") else element_or_id
    except Exception:
        raise ValueError("Cannot extract ElementId from input: {}".format(
            type(element_or_id).__name__))
    try:
        return int(eid.Value)
    except (AttributeError, TypeError):
        pass
    try:
        return int(eid.IntegerValue)
    except (AttributeError, TypeError):
        raise ValueError("Cannot read ID value from: {}".format(
            type(element_or_id).__name__))


def make_element_id(id_value):
    """
    Create a DB.ElementId from an integer value.
    Compatible with Revit 2024, 2025, 2026, and 2027.
    Tries System.Int64 constructor first (2024+), falls back to int.
    Raises ValueError if the ElementId cannot be created or input is invalid.
    """
    if id_value is None:
        raise ValueError("Cannot create ElementId from None")
    try:
        int_val = int(id_value)
    except (TypeError, ValueError):
        raise ValueError("Cannot create ElementId from {}: not a valid integer".format(
            repr(id_value)))
    try:
        import System
        return DB.ElementId(System.Int64(int_val))
    except (TypeError, OverflowError, ImportError):
        pass
    try:
        return DB.ElementId(int_val)
    except Exception as e:
        raise ValueError("Cannot create ElementId from {}: {}".format(
            id_value, str(e)))


def find_family_symbol_safely(doc, target_family_name, target_type_name=None):
    """
    Safely find a family symbol by name.
    Uses get_element_name() for consistent string handling in IronPython.
    """
    try:
        collector = DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)

        for symbol in collector:
            try:
                fam_name = sanitize_string(symbol.Family.Name)
            except Exception:
                continue
            if fam_name == target_family_name:
                if not target_type_name or get_element_name(symbol) == target_type_name:
                    return symbol
        return None
    except Exception as e:
        logger.error("Error finding family symbol: %s", str(e))
        return None
