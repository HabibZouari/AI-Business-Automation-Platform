"""Pydantic base for model-produced data (structured outputs and tool arguments).

Smaller models frequently encode arrays/objects as JSON *strings* (sometimes with trailing
commas). This base decodes such strings before normal validation. For optional fields that
are still undecodable, the field's empty default is used; required fields still fail
validation, so nothing is silently invented.
"""
import json
import typing

from pydantic import BaseModel, model_validator


def _is_container(annotation) -> tuple[bool, bool]:
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    is_list = origin is list or any(typing.get_origin(a) is list for a in args)
    is_dict = origin is dict or any(typing.get_origin(a) is dict for a in args)
    return is_list or is_dict, is_list


class LenientModel(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _decode_json_strings(cls, data):
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for name, field in cls.model_fields.items():
            value = data.get(name)
            if value is None and name in data and not field.is_required():
                data.pop(name)  # explicit null for an optional field -> use the field default
                continue
            if not isinstance(value, str):
                continue
            container, is_list = _is_container(field.annotation)
            if not container:
                continue
            text = value.strip().rstrip(",; \n")
            decoded = None
            if text[:1] in ("[", "{"):
                try:
                    decoded = json.loads(text)
                except ValueError:
                    decoded = None
            elif is_list and text and "," in text and text[:1] not in ("[", "{"):
                decoded = [part.strip().strip("'\"") for part in text.split(",") if part.strip()]
            if decoded is not None:
                data[name] = decoded
            elif not field.is_required():
                data[name] = field.get_default(call_default_factory=True)
        return data
