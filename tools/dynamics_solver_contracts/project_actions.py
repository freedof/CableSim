"""Shared public engineering actions. Descriptions grant no permissions."""
VERSION = 1


def action(code, label, permission, effect, fields, verify):
    return dict(version=VERSION, area=code, label=label, permission=permission, effect=effect,
                arguments=fields.split(), approval=effect != "read", verify=verify,
                requires_page=effect != "read" or verify in ("draft", "list_revisions"),
                retry="request_id" if verify in ("get_revision", "get_operation") else "preview")


ACTIONS = {
    "project.list": action("P01", "查看工程与权限", "read", "read", "", "list_projects"),
    "project.open": action("P01", "进入工程", "read", "page", "project", "project_id"),
    "project.create": action("P02", "新建空工程", "workspace", "write", "name", "get_operation"),
    "case.list": action("P03", "列出工况", "read", "read", "project", "list_cases"),
    "case.open": action("P03", "打开工况", "read", "page", "project case", "revision_id"),
    "template.list": action("P04", "查看工况模板", "read", "read", "", "list_templates"),
    "draft.template": action("P04", "从模板建稿", "write", "page", "project template name", "describe_input"),
    "draft.blank": action("P05", "新建空白工况", "write", "page", "project name fields", "draft"),
    "draft.fill": action("P05", "填写空白草稿", "write", "page", "fields", "draft"),
    "draft.inspect": action("P05", "查看建模草稿", "read", "read", "", "draft"),
    "draft.review": action("P05", "核对建模输入", "write", "interaction", "", "input_review"),
    "draft.import": action("P05", "导入 JSON 或 ZIP", "write", "interaction", "project", "file_picker"),
    "case.save": action("P06", "保存工况版本", "write", "write", "name", "get_revision"),
    "case.save_as": action("P07", "另存为新工况", "write", "write", "project name", "get_revision"),
    "draft.copy": action("P07", "复制指定版本为草稿", "write", "page", "project case revision name", "draft"),
    "case.rename": action("P08", "重命名当前工况", "write", "write", "name", "get_case"),
    "revision.list": action("P09", "查看输入版本", "read", "read", "", "list_revisions"),
    "draft.restore": action("P09", "恢复版本为草稿", "write", "page", "revision", "draft"),
    "draft.from_run": action("P10", "从当前运行输入建稿", "write", "page", "", "get_run_input"),
}


# Preprocessing candidates are computed by the page's F23 contracts, not by the model.
MODELING = {
    "geometry.import": action("M06", "导入外部缆形", "write", "interaction", "fields", "centerline"),
    "geometry.list": action("M06", "查看工程几何库", "read", "read", "", "list_geometry"),
    "geometry.use": action("M06", "引用工程缆形版本", "write", "page", "version", "centerline"),
    "material.sections": action("M07", "设置分段材料", "write", "page", "materials sections", "sections"),
    "material.change": action("M07", "调整单段材料参数", "write", "page", "index field factor value", "sections"),
    "material.uniform": action("M07", "恢复均匀材料", "write", "page", "", "sections"),
    "mesh.remesh": action("M06", "重划网格与载荷重绑", "write", "page", "ds policy bindings", "mesh"),
    "load.point": action("M16", "设置集中力", "write", "page", "index target force", "loads"),
    "load.adjust": action("M16", "调整原集中力", "write", "page", "index factor force", "loads"),
    "load.distributed": action("M17", "设置分布力", "write", "page", "index reference s0 s1 force_per_length", "loads"),
    "load.spring": action("M18", "设置弹簧阻尼", "write", "page", "index target anchor anchor_velocity stiffness damping rest_length", "loads"),
    "load.remove": action("M16", "删除指定载荷", "write", "page", "type index", "loads"),
    "load.scale": action("M19", "设置载荷时间函数", "write", "page", "type index function", "loads"),
    "boundary.motion": action("M09", "设置拖点运动", "write", "page", "motion position", "boundary"),
    "boundary.trajectory": action("M09", "导入拖点轨迹 CSV", "write", "interaction", "", "trajectory"),
    "boundary.platform": action("M10", "设置平台位姿与缆口偏移", "write", "page", "motion", "boundary"),
    "boundary.connection": action("M10", "设置缆口连接", "write", "page", "moment", "boundary"),
}
ACTIONS.update(MODELING)
