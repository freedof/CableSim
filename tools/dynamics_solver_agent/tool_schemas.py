"""Argument descriptions for the legacy adapters. Business validators remain authoritative."""
from . import batch_workflow, knowledge_queries, planner, view_commands


def obj(properties, required=()):
    return dict(type="object", properties=properties, required=list(required), additionalProperties=False)


def number(unit, **limits):
    return dict(type="number", unit=unit, **limits)


def choice(values):
    return dict(type="string", enum=list(values))


def vector(unit):
    return dict(type="array", items=number(unit), minItems=3, maxItems=3, unit=unit)


def parameter(unit):
    if isinstance(unit, tuple):
        return choice(unit)
    if unit == "integer":
        return dict(type="integer", minimum=1)
    if unit.startswith("vector3 "):
        return vector(unit.split()[1])
    return number(unit)


def plan(name, spec):
    fields = {}
    if name == "update_parameters":
        fields["changes"] = dict(obj({k: parameter(v) for k, v in planner.PARAMETERS.items()}),
                                 minProperties=1)
    elif name == "run_batch":
        axis = obj(dict(key=choice(batch_workflow.AXES),
                        values=dict(type="array", items=dict(type="number"), minItems=1,
                                    maxItems=32, uniqueItems=True)), ("key", "values"))
        fields["axes"] = dict(type="array", items=axis, maxItems=3, units=dict(batch_workflow.AXES),
                              description="已保存工况批次用空数组；扫描需 1 至 3 个不同参数，组合不超过 32 组。")
    elif spec.channel == "evidence":
        fields = dict(runs=dict(type="array", minItems=1, maxItems=3,
                                items=dict(type="object", contract="bound_run")),
                      query=dict(type="object", contract="assessment." + name))
    elif name == "set_view":
        fields["angle"] = choice(view_commands.ENUMS["angle"])
    elif name == "set_playback_time":
        fields["time_s"] = number("s", minimum=0)
    elif name == "set_cloud":
        fields["field"] = dict(type="string", contract="output.clouds")
    elif name == "select_result":
        fields = dict(kind=choice(("node", "edge", "sample")), index=dict(type="integer", minimum=0))
    if set(spec.arguments) != set(fields):
        raise ValueError("计划工具参数未映射：" + name)
    return obj(fields, spec.arguments)


def project(name, fields):
    # These are resolved arguments, not raw model input: the original parser can
    # supply optional values and null placeholders from the active workbench.
    types = {key: dict(type="string") for key in ("type", "field", "version", "template")}
    types.update({key: dict(type=["string", "null"]) for key in ("name", "case", "revision", "project")})
    types.update({key: dict(type="object", contract=name + "." + key)
                  for key in ("fields", "motion", "function", "target")})
    types.update({key: dict(type="array", items=dict(type="object", contract=name + "." + key))
                  for key in ("materials", "sections")})
    types.update(index=dict(type=["integer", "null"], minimum=0), factor=number("1"),
                 value=dict(type="number", contract="material.property_unit"),
                 reference=choice(("material", "fairlead")), s0=number("m"), s1=number("m"),
                 stiffness=number("N/m"), damping=number("N s/m"), rest_length=number("m", minimum=0), force=vector("N"),
                 anchor=vector("m"), anchor_velocity=vector("m/s"), force_per_length=vector("N/m"),
                 position=dict(vector("m"), type=["array", "null"]), moment=vector("N m"))
    if name == "mesh.remesh":
        policy = obj(dict(kind=choice(("uniform", "local", "graded", "curvature")),
                          start=number("m"), end=number("m"), fine=number("m"),
                          threshold=number("1/m"), breaks=dict(type="array", items=number("m"))), ("kind",))
        types.update(ds=number("m", exclusiveMinimum=0), policy=policy,
                     bindings=dict(type="object", contract="mesh.load_bindings"))
    required = {
        "mesh.remesh": fields, "material.sections": fields, "load.scale": fields, "load.remove": fields,
        "material.change": ("index", "field"), "load.adjust": ("index",),
        "load.point": ("target", "force"), "boundary.motion": ("motion",),
        "boundary.platform": ("motion",), "case.open": ("case",), "geometry.use": ("version",),
        "draft.template": ("template",), "project.open": ("project",), "project.create": ("name",),
        "case.rename": ("name",), "draft.restore": ("revision",), "draft.fill": ("fields",),
        "load.distributed": ("reference", "s0", "s1", "force_per_length"),
        "load.spring": ("target", "anchor", "stiffness", "damping"),
    }
    return obj({key: types[key] for key in fields}, required.get(name, ()))


def knowledge(name, fields):
    types = {k: choice(v) for k, v in knowledge_queries.CONDITIONS.items()}
    types.update(route=choice(("line", "wet", "dry")), limit=dict(type="integer", minimum=1, maximum=3),
                 hold_s=number("s", minimum=0), current_mps=number("m/s", minimum=0),
                 ei=number("N m2", minimum=0), search=dict(type="object", contract="previous_search"),
                 require_copy=dict(type="boolean"), platform=dict(type="boolean"))
    required = fields if name in knowledge_queries.DETAILS else (
        ("query",) if name in ("get_parameter_schema", "search_knowledge") else ())
    return obj({k: types.get(k, dict(type="string", minLength=1, maxLength=200)) for k in fields}, required)


def view(keys):
    types = {k: choice(v) for k, v in view_commands.ENUMS.items()}
    types.update({k: dict(type="boolean") for k in view_commands.FLAGS | {"overlay"}})
    types.update({k: number("s") for k in ("time_s", "window_s", "at_s")})
    types.update(station_m=number("m"), distance_m=number("m"), rate=number("1", enum=list(view_commands.RATES)),
                 event_frame=choice(("before", "after")), window_s=number("s", enum=[0.025, 0.1, 0.5, 1, 5]),
                 scale=dict(type=["string", "array"]), period_s=dict(type=["string", "array"], unit="s"),
                 trace=choice(view_commands.TRACES), profile=choice(view_commands.PROFILE))
    return dict(obj({k: dict(types.get(k, dict(type="string")), description=view_commands.FIELDS[k])
                     for k in sorted(keys)}), minProperties=1)


def skill(inputs):
    props = {}
    for name, spec in inputs.items():
        if "one_of" in spec:
            props[name] = dict(type="object", oneOf=[obj({k: dict(type="integer", minimum=1, maximum=100000) if k == "segments"
                                                          else number("m", exclusiveMinimum=0)}, (k,))
                                                      for k in spec["one_of"]])
            continue
        if "enum" in spec:
            props[name] = choice(spec["enum"])
            continue
        kind = spec["type"]
        if kind in ("run_ref_list", "number_list"):
            field = dict(type="array", items=dict(type="object", contract="bound_run") if kind == "run_ref_list"
                         else number(spec["unit"]), minItems=spec["min_items"], maxItems=spec["max_items"])
        elif kind == "revision_ref":
            field = dict(type="object", contract="bound_revision")
        elif kind in ("number", "integer"):
            field = dict(type=kind)
        else:
            raise ValueError("未知技能参数类型")
        for key, dest in (("unit", "unit"), ("min", "minimum"), ("max", "maximum")):
            if key in spec:
                field[dest] = spec[key]
        props[name] = field
    return obj(props, (k for k, v in inputs.items() if not v.get("optional")))
