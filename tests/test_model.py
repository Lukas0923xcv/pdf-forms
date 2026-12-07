"""The field list that travels between server and browser."""

from __future__ import annotations

import pytest

from pdf_forms import errors
from pdf_forms.model import Field, merge_client_fields


def acro():
    return Field(id="a9", page=0, type="text", label="Vorname", bbox=[0.3, 0.1, 0.7, 0.12], source="acroform",
                 name="f1", xref=9)


def test_first_page_survives_serialisation():
    data = acro().to_dict()
    assert data["page"] == 0 and data["required"] is False and data["enabled"] is True
    assert "group" not in data and "mirrors" not in data


def test_acroform_fields_keep_their_geometry():
    edited = {"id": "a9", "page": 3, "type": "multiline", "label": "Rufname", "bbox": [0, 0, 1, 1], "required": True,
              "name": "evil", "xref": 1}
    [f] = merge_client_fields([acro()], [edited], page_count=1)
    assert (f.label, f.type, f.required) == ("Rufname", "multiline", True)
    assert (f.page, f.bbox, f.name, f.xref, f.source) == (0, [0.3, 0.1, 0.7, 0.12], "f1", 9, "acroform")


def test_acroform_fields_left_out_are_switched_off_not_lost():
    [f] = merge_client_fields([acro()], [], page_count=1)
    assert f.id == "a9" and f.enabled is False


def test_manual_fields_are_validated():
    new = {"id": "m1", "page": 0, "type": "checkbox", "label": " Ja ", "bbox": [0.5, 0.5, 0.52, 0.515]}
    [_, f] = merge_client_fields([acro()], [acro().to_dict(), new], page_count=1)
    assert (f.id, f.type, f.label, f.source) == ("m1", "checkbox", "Ja", "manual")
    for broken in (
        {**new, "type": "select"},
        {**new, "page": 4},
        {**new, "bbox": [0.5, 0.5, 0.5, 0.5]},
        {**new, "bbox": "x"},
        {**new, "id": "../etc"},
    ):
        with pytest.raises(errors.AppError):
            merge_client_fields([acro()], [broken], page_count=1)
    with pytest.raises(errors.AppError):
        merge_client_fields([], [new, new], page_count=1)


def test_layout_hints_are_dropped_when_a_detected_box_moves():
    detected = Field(id="d1", page=0, type="multiline", label="Bemerkung", bbox=[0.1, 0.5, 0.9, 0.6],
                     rules=[[0.3, 0.9, 0.53], [0.1, 0.9, 0.56], [0.1, 0.9, 0.59]], valign="top")
    same = merge_client_fields([detected], [detected.to_dict()], page_count=1)[0]
    assert same.rules == detected.rules and same.valign == "top" and same.source == "detected"
    moved = merge_client_fields([detected], [{**detected.to_dict(), "bbox": [0.1, 0.52, 0.9, 0.62]}], page_count=1)[0]
    assert moved.rules is None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf")])
def test_positions_that_are_not_numbers_are_refused(bad):
    drawn = {"id": "n1", "page": 0, "type": "text", "label": "Neu", "bbox": [0.1, 0.1, bad, 0.2]}
    with pytest.raises(errors.AppError):
        merge_client_fields([], [drawn], page_count=1)
