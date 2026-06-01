import os
import re

import bpy
from bpy.props import StringProperty
from bpy.types import Operator, Panel


TOKEN_PATTERN = re.compile(r"[^a-z0-9_]+")
BLOCK_PATTERN = re.compile(
    r'(?ms)^\s*"(?P<name>[^"]+)"\s+\(\s+"(?P<gdf>[^"]+)"\s+\)\s*'
    r'\{\s*(?P<body>.*?)^\s*\}'
)


def preferences(context):
    addon = context.preferences.addons.get(__package__)
    if addon is None:
        return None
    return addon.preferences


def normalize_token(value):
    value = value.strip().lower()
    value = TOKEN_PATTERN.sub("_", value)
    value = re.sub(r"_+", "_", value)
    return value.strip("_")


def normalize_prefix(value):
    return normalize_token(value).strip("_")


def prefix_folder(prefix):
    return "_" + prefix


def asset_name(prefix, name):
    token = normalize_token(name)
    if token == prefix or token.startswith(prefix + "_"):
        return token
    return prefix + "_" + token


def scene_meshes(context):
    return [obj for obj in context.scene.objects if obj.type == "MESH"]


def primary_mesh(context):
    active = context.active_object
    if active is not None and active.type == "MESH":
        return active

    for obj in context.selected_objects:
        if obj.type == "MESH":
            return obj

    meshes = scene_meshes(context)
    if meshes:
        return meshes[0]

    return None


def armature_for_xanim(context):
    active = context.active_object
    if active is not None:
        if active.type == "ARMATURE":
            return active
        if active.type == "MESH":
            for modifier in active.modifiers:
                if modifier.type == "ARMATURE" and modifier.object is not None:
                    return modifier.object

    for obj in context.selected_objects:
        if obj.type == "ARMATURE":
            return obj

    for obj in context.scene.objects:
        if obj.type == "ARMATURE":
            return obj

    return None


def output_root(context):
    prefs = preferences(context)
    if prefs is None:
        raise ValueError("Addon preferences are not available")

    root = bpy.path.abspath(prefs.bo3_path).strip()
    if not root:
        raise ValueError("Set the Black Ops III path first")

    if not os.path.isdir(root):
        raise ValueError("Black Ops III path does not exist")

    return root


def active_prefix(context, source_obj=None):
    if source_obj is None:
        source_obj = primary_mesh(context)
    if source_obj is None:
        raise ValueError("No mesh found to imitate")

    prefix = normalize_prefix(source_obj.name)
    if not prefix:
        raise ValueError("The mesh name cannot be used as a prefix")
    return prefix


def map_prefix(context):
    prefs = preferences(context)
    if prefs is None:
        raise ValueError("Addon preferences are not available")

    prefix = normalize_prefix(prefs.bo3_map_prefix)
    if not prefix:
        raise ValueError("Set the Map Prefix first")
    return prefix


def model_export_dir(context, mesh_obj):
    return os.path.join(
        output_root(context),
        "model_export",
        prefix_folder(map_prefix(context)),
        normalize_token(mesh_obj.name)
    )


def xmodel_gdt_dir(context, mesh_obj):
    return os.path.join(
        output_root(context),
        "model_export",
        prefix_folder(map_prefix(context)),
        normalize_token(mesh_obj.name)
    )


def xanim_export_dir(context, armature_obj):
    return os.path.join(
        output_root(context),
        "xanim_export",
        prefix_folder(map_prefix(context)),
        normalize_token(armature_obj.name)
    )


def linked_images_from_socket(socket, visited=None):
    if visited is None:
        visited = set()

    images = []
    for link in socket.links:
        node = link.from_node
        node_key = node.as_pointer()
        if node_key in visited:
            continue
        visited.add(node_key)

        if node.type == "TEX_IMAGE" and node.image is not None:
            images.append(node.image)
            continue

        input_names = [node_input.name for node_input in node.inputs]
        if "Color" in input_names:
            input_names.remove("Color")
            input_names.insert(0, "Color")

        for input_name in input_names:
            child_socket = node.inputs.get(input_name)
            if child_socket is not None and child_socket.is_linked:
                images.extend(linked_images_from_socket(child_socket, visited))

    return images


def image_from_input(node, input_names):
    for input_name in input_names:
        socket = node.inputs.get(input_name)
        if socket is None or not socket.is_linked:
            continue
        images = linked_images_from_socket(socket)
        if images:
            return images[0]
    return None


def fallback_image(material, needles):
    if material is None or not material.use_nodes or material.node_tree is None:
        return None

    for node in material.node_tree.nodes:
        if node.type != "TEX_IMAGE" or node.image is None:
            continue
        haystack = ("%s %s %s" % (node.name, node.label, node.image.name)).lower()
        if any(needle in haystack for needle in needles):
            return node.image

    return None


def material_images(material):
    base_color = None
    normal = None

    if material is not None and material.use_nodes and material.node_tree is not None:
        for node in material.node_tree.nodes:
            if node.type != "BSDF_PRINCIPLED":
                continue
            if base_color is None:
                base_color = image_from_input(node, ("Base Color", "Color"))
            if normal is None:
                normal = image_from_input(node, ("Normal",))
            if base_color is not None and normal is not None:
                break

    if base_color is None:
        base_color = fallback_image(material, ("base", "albedo", "diffuse", "color"))

    if normal is None:
        normal = fallback_image(material, ("normal", "nrm", "_n"))

    return base_color, normal


def image_key(image):
    if image is None:
        return ""

    filepath = getattr(image, "filepath", "")
    if filepath:
        return os.path.normcase(os.path.abspath(bpy.path.abspath(filepath)))

    return "image:" + image.name.lower()


def scene_materials(context):
    materials = []
    seen = set()
    for obj in scene_meshes(context):
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material.name in seen:
                continue
            seen.add(material.name)
            materials.append(material)
    return materials


def mesh_materials(mesh_obj):
    materials = []
    seen = set()
    for slot in mesh_obj.material_slots:
        material = slot.material
        if material is None or material.name in seen:
            continue
        seen.add(material.name)
        materials.append(material)
    return materials


def write_image_as_tif(image, filepath):
    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    old_filepath_raw = getattr(image, "filepath_raw", "")
    old_file_format = getattr(image, "file_format", "")

    try:
        image.filepath_raw = filepath
        image.file_format = "TIFF"
        image.save()
    finally:
        image.filepath_raw = old_filepath_raw
        image.file_format = old_file_format


def unique_name(base, material, used):
    candidate = base
    index = 1
    while candidate in used:
        existing = bpy.data.materials.get(candidate)
        if existing is material:
            break
        candidate = "%s_%03d" % (base, index)
        index += 1
    used.add(candidate)
    return candidate


def rename_materials(context):
    mesh_obj = primary_mesh(context)
    prefix = active_prefix(context, mesh_obj)
    materials = scene_materials(context)
    scene_names = {material.name for material in materials}
    used = {
        material.name for material in bpy.data.materials
        if material.name not in scene_names
    }
    count = 0

    for material in materials:
        new_name = unique_name(asset_name(prefix, material.name), material, used)
        if material.name != new_name:
            material.name = new_name
            count += 1

    return count


def merge_materials(context):
    masters = {}
    replacements = {}

    for material in scene_materials(context):
        base_color, normal = material_images(material)
        signature = (image_key(base_color), image_key(normal))
        if not signature[0] and not signature[1]:
            continue
        if signature in masters:
            replacements[material.name] = masters[signature]
        else:
            masters[signature] = material

    for obj in scene_meshes(context):
        for slot in obj.material_slots:
            material = slot.material
            if material is not None and material.name in replacements:
                slot.material = replacements[material.name]

    removed = 0
    for material_name in list(replacements.keys()):
        material = bpy.data.materials.get(material_name)
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material)
            removed += 1

    return len(replacements), removed


def remove_untextured_materials(context):
    untextured_names = set()

    for material in scene_materials(context):
        base_color, normal = material_images(material)
        if base_color is None:
            untextured_names.add(material.name)

    cleared_slots = 0
    for obj in scene_meshes(context):
        for slot in obj.material_slots:
            material = slot.material
            if material is not None and material.name in untextured_names:
                slot.material = None
                cleared_slots += 1

    removed_materials = 0
    for material_name in untextured_names:
        material = bpy.data.materials.get(material_name)
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material)
            removed_materials += 1

    return removed_materials, cleared_slots


def export_textures(context):
    exported = 0
    skipped = 0

    for mesh_obj in scene_meshes(context):
        directory = model_export_dir(context, mesh_obj)
        for material in mesh_materials(mesh_obj):
            base_color, normal = material_images(material)
            material_name = material.name

            if base_color is not None:
                write_image_as_tif(
                    base_color,
                    os.path.join(directory, material_name + ".tif")
                )
                exported += 1
            else:
                skipped += 1

            if normal is not None:
                write_image_as_tif(
                    normal,
                    os.path.join(directory, material_name + "_n.tif")
                )
                exported += 1

    return exported, skipped


def render_block(template, name, replacements):
    header = '    "%s" ( "%s" )' % (name, template["gdf"])
    block = header + "\n\t{\n" + template["body"].rstrip() + "\n\t}"

    for key, value in replacements.items():
        pattern = re.compile(r'(?m)^(\s*"%s"\s+)"[^"]*"' % re.escape(key))
        block = pattern.sub(
            lambda match: match.group(1) + '"' + gdt_value(value) + '"',
            block
        )

    return block


def gdt_value(value):
    return str(value).replace('"', '\\"')


def read_gdt_templates():
    template_path = os.path.join(os.path.dirname(__file__), "example.gdt")
    if not os.path.exists(template_path):
        raise ValueError("example.gdt is missing from the addon folder")

    with open(template_path, "r", encoding="utf-8") as handle:
        data = handle.read()

    templates = {}
    for match in BLOCK_PATTERN.finditer(data):
        block = {
            "name": match.group("name"),
            "gdf": match.group("gdf"),
            "body": match.group("body").strip("\n")
        }
        body = block["body"]

        if block["gdf"] == "image.gdf" and '"semantic" "diffuseMap"' in body:
            templates["diffuse_image"] = block
        elif block["gdf"] == "image.gdf" and '"semantic" "normalMap"' in body:
            templates["normal_image"] = block
        elif block["gdf"] == "material.gdf":
            templates["material"] = block
        elif block["gdf"] == "xmodel.gdf":
            templates["xmodel"] = block

    missing = [
        name for name in ("diffuse_image", "normal_image", "material", "xmodel")
        if name not in templates
    ]
    if missing:
        raise ValueError("example.gdt is missing required blocks: " + ", ".join(missing))

    return templates


def make_gdt(context):
    mesh_obj = primary_mesh(context)
    if mesh_obj is None:
        raise ValueError("No mesh found in the scene")

    prefix = active_prefix(context, mesh_obj)
    mesh_name = normalize_token(mesh_obj.name)
    model_name = asset_name(prefix, mesh_name)
    model_folder = prefix_folder(map_prefix(context))
    templates = read_gdt_templates()

    blocks = []
    for material in mesh_materials(mesh_obj):
        material_name = material.name
        base_color, normal = material_images(material)
        color_map = ""
        normal_map = ""

        if base_color is not None:
            color_map = "i_mtl_" + material_name
            blocks.append(render_block(
                templates["diffuse_image"],
                color_map,
                {
                    "baseImage": "model_export/%s/%s/%s.tif" % (
                        model_folder,
                        mesh_name,
                        material_name
                    )
                }
            ))

        if normal is not None:
            normal_map = "i_" + material_name + "_n"
            blocks.append(render_block(
                templates["normal_image"],
                normal_map,
                {
                    "baseImage": "model_export/%s/%s/%s_n.tif" % (
                        model_folder,
                        mesh_name,
                        material_name
                    )
                }
            ))

        blocks.append(render_block(
            templates["material"],
            material_name,
            {
                "colorMap": color_map,
                "normalMap": normal_map
            }
        ))

    blocks.append(render_block(
        templates["xmodel"],
        model_name,
        {
            "filename": "%s\\\\%s\\\\%s.XMODEL_BIN" % (
                model_folder,
                mesh_name,
                model_name
            )
        }
    ))

    directory = xmodel_gdt_dir(context, mesh_obj)
    os.makedirs(directory, exist_ok=True)
    filepath = os.path.join(directory, mesh_name + ".gdt")

    with open(filepath, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("{\n")
        handle.write("\n".join(blocks))
        handle.write("\n}\n")

    return filepath


def export_xmodel_bin(context, operator):
    mesh_obj = primary_mesh(context)
    if mesh_obj is None:
        raise ValueError("No mesh found in the scene")

    prefix = active_prefix(context, mesh_obj)
    directory = model_export_dir(context, mesh_obj)
    os.makedirs(directory, exist_ok=True)

    filepath = os.path.join(
        directory,
        asset_name(prefix, mesh_obj.name) + ".XMODEL_BIN"
    )

    from . import export_xmodel

    previous_active = context.view_layer.objects.active
    if context.active_object is None or context.active_object.type not in {"MESH", "ARMATURE"}:
        context.view_layer.objects.active = mesh_obj

    try:
        return export_xmodel.save(
            operator,
            context,
            filepath=filepath,
            target_format="XMODEL_BIN",
            version="7",
            use_selection=False,
            global_scale=1.0,
            apply_unit_scale=True,
            apply_modifiers=False,
            modifier_quality="PREVIEW",
            use_vertex_colors=True,
            use_vertex_colors_alpha=False,
            use_vertex_colors_alpha_mode="PRIMARY",
            use_vertex_cleanup=False,
            use_armature=True,
            use_weight_min=False,
            use_weight_min_threshold=0.010097
        )
    finally:
        if previous_active is not None and bpy.data.objects.get(previous_active.name) is not None:
            context.view_layer.objects.active = previous_active


def export_xanim_bin(context, operator):
    armature_obj = armature_for_xanim(context)
    if armature_obj is None:
        raise ValueError("No armature found in the scene")

    mesh_obj = primary_mesh(context)
    if mesh_obj is not None:
        prefix = active_prefix(context, mesh_obj)
    else:
        prefix = map_prefix(context)
    directory = xanim_export_dir(context, armature_obj)
    os.makedirs(directory, exist_ok=True)

    action = None
    if armature_obj.animation_data is not None:
        action = armature_obj.animation_data.action
    if action is None:
        raise ValueError("The selected armature has no active action")

    filename_source = action.name
    filepath = os.path.join(
        directory,
        asset_name(prefix, filename_source) + ".XANIM_BIN"
    )

    previous_active = context.view_layer.objects.active
    previous_selected = list(context.selected_objects)

    bpy.ops.object.select_all(action="DESELECT")
    armature_obj.select_set(True)
    context.view_layer.objects.active = armature_obj

    from . import export_xanim

    try:
        return export_xanim.save(
            operator,
            context,
            filepath=filepath,
            target_format="XANIM_BIN",
            use_selection=False,
            global_scale=1.0,
            apply_unit_scale=True,
            use_all_actions=False,
            filename_format="%action",
            use_notetracks=True,
            use_notetrack_mode="ACTION",
            use_notetrack_file=False,
            use_notetrack_format="1",
            use_frame_range_mode="ACTION",
            frame_start=context.scene.frame_start,
            frame_end=context.scene.frame_end,
            use_custom_framerate=False,
            use_framerate=30
        )
    finally:
        bpy.ops.object.select_all(action="DESELECT")
        for obj in previous_selected:
            if bpy.data.objects.get(obj.name) is not None:
                obj.select_set(True)
        if previous_active is not None and bpy.data.objects.get(previous_active.name) is not None:
            context.view_layer.objects.active = previous_active


class COD_BO3_OT_select_path(Operator):
    bl_idname = "cod_bo3.select_path"
    bl_label = "Browse Black Ops III Path"
    bl_description = "Select the Black Ops III root folder"

    filepath: StringProperty(subtype="DIR_PATH")
    directory: StringProperty(subtype="DIR_PATH")

    def execute(self, context):
        prefs = preferences(context)
        if prefs is None:
            self.report({"ERROR"}, "Addon preferences are not available")
            return {"CANCELLED"}

        selected_path = self.directory or self.filepath
        if selected_path and os.path.isfile(selected_path):
            selected_path = os.path.dirname(selected_path)

        prefs.bo3_path = selected_path
        try:
            bpy.ops.wm.save_userpref()
        except RuntimeError:
            pass

        return {"FINISHED"}

    def invoke(self, context, event):
        prefs = preferences(context)
        if prefs is not None and prefs.bo3_path:
            self.directory = bpy.path.abspath(prefs.bo3_path)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}


class COD_BO3_OT_rename_materials(Operator):
    bl_idname = "cod_bo3.rename_materials"
    bl_label = "Imitate Mesh Name"
    bl_description = "Rename all scene materials with the active mesh name as prefix"

    def execute(self, context):
        try:
            count = rename_materials(context)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        self.report({"INFO"}, "Renamed %d material(s)" % count)
        return {"FINISHED"}


class COD_BO3_OT_merge_materials(Operator):
    bl_idname = "cod_bo3.merge_materials"
    bl_label = "Merge Materials"
    bl_description = "Merge scene materials that use the same texture set"

    def execute(self, context):
        merged, removed = merge_materials(context)
        self.report({"INFO"}, "Merged %d material(s), removed %d unused material(s)" % (merged, removed))
        return {"FINISHED"}


class COD_BO3_OT_remove_untextured_materials(Operator):
    bl_idname = "cod_bo3.remove_untextured_materials"
    bl_label = "Remove Untextured Materials"
    bl_description = "Remove scene materials without a Base Color texture"

    def execute(self, context):
        removed_materials, removed_slots = remove_untextured_materials(context)
        self.report({"INFO"}, "Removed %d material(s), cleared %d slot(s)" % (removed_materials, removed_slots))
        return {"FINISHED"}


class COD_BO3_OT_export_textures(Operator):
    bl_idname = "cod_bo3.export_textures"
    bl_label = "Textures"
    bl_description = "Export base color and normal textures as TIF files"

    def execute(self, context):
        try:
            exported, skipped = export_textures(context)
        except (RuntimeError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        self.report({"INFO"}, "Exported %d texture(s), skipped %d material(s) without base color" % (exported, skipped))
        return {"FINISHED"}


class COD_BO3_OT_export_gdt(Operator):
    bl_idname = "cod_bo3.export_gdt"
    bl_label = "GDT"
    bl_description = "Generate a BO3 GDT file for the active mesh"

    def execute(self, context):
        try:
            filepath = make_gdt(context)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        self.report({"INFO"}, "Created %s" % filepath)
        return {"FINISHED"}


class COD_BO3_OT_export_xmodel_bin(Operator):
    bl_idname = "cod_bo3.export_xmodel_bin"
    bl_label = "xmodel_bin"
    bl_description = "Export the model as XMODEL_BIN"

    def execute(self, context):
        try:
            result = export_xmodel_bin(context, self)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        if result:
            self.report({"ERROR"}, result)
            return {"CANCELLED"}

        self.report({"INFO"}, "XMODEL_BIN export finished")
        return {"FINISHED"}


class COD_BO3_OT_export_xanim_bin(Operator):
    bl_idname = "cod_bo3.export_xanim_bin"
    bl_label = "xanim_bin"
    bl_description = "Export the active animation as XANIM_BIN"

    def execute(self, context):
        try:
            result = export_xanim_bin(context, self)
        except ValueError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        if result:
            self.report({"ERROR"}, result)
            return {"CANCELLED"}

        self.report({"INFO"}, "XANIM_BIN export finished")
        return {"FINISHED"}


class COD_BO3_PT_panel(Panel):
    bl_idname = "COD_BO3_PT_panel"
    bl_label = "CoD Blender Ops III"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "CoD BO3"

    def draw(self, context):
        layout = self.layout
        prefs = preferences(context)

        row = layout.row(align=True)
        if prefs is not None:
            row.prop(prefs, "bo3_path", text="Black Ops III path")
        row.operator(COD_BO3_OT_select_path.bl_idname, text="", icon="FILE_FOLDER")
        if prefs is not None:
            layout.prop(prefs, "bo3_map_prefix", text="Map Prefix")

        box = layout.box()
        box.label(text="Materials")
        box.operator(COD_BO3_OT_rename_materials.bl_idname)
        box.operator(COD_BO3_OT_remove_untextured_materials.bl_idname)

        box = layout.box()
        box.label(text="Tools")
        box.operator(COD_BO3_OT_merge_materials.bl_idname, text="Merge Materials")

        box = layout.box()
        box.label(text="Export")
        row = box.row(align=True)
        row.operator(COD_BO3_OT_export_textures.bl_idname, text="Textures")
        row.operator(COD_BO3_OT_export_gdt.bl_idname, text="GDT")
        row = box.row(align=True)
        row.operator(COD_BO3_OT_export_xmodel_bin.bl_idname, text="xmodel_bin")
        row.operator(COD_BO3_OT_export_xanim_bin.bl_idname, text="xanim_bin")


classes = (
    COD_BO3_OT_select_path,
    COD_BO3_OT_rename_materials,
    COD_BO3_OT_merge_materials,
    COD_BO3_OT_remove_untextured_materials,
    COD_BO3_OT_export_textures,
    COD_BO3_OT_export_gdt,
    COD_BO3_OT_export_xmodel_bin,
    COD_BO3_OT_export_xanim_bin,
    COD_BO3_PT_panel
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    if hasattr(bpy.types.Scene, "cod_bo3_ops"):
        del bpy.types.Scene.cod_bo3_ops
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
