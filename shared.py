# ##### BEGIN GPL LICENSE BLOCK #####
#
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software Foundation,
#  Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA.
#
# ##### END GPL LICENSE BLOCK #####

# <pep8 compliant>

plugin_preferences = None


def get_metadata_string(filepath):
    import bpy
    msg = "// Exported using Blender v%s\n" % bpy.app.version_string
    msg += "// Export filename: '%s'\n" % filepath.replace("\\", "/")
    if bpy.data.filepath is None:
        source_file = "<none>"
    else:
        source_file = bpy.data.filepath.replace('\\', '/')
    msg += "// Source filename: '%s'\n" % source_file
    return msg


def _get_action_channelbag(strip, slot):
    channelbag_getter = getattr(strip, "channelbag", None)
    if callable(channelbag_getter):
        try:
            channelbag = channelbag_getter(slot)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            channelbag = None
        if channelbag is not None:
            return channelbag

    channels_getter = getattr(strip, "channels", None)
    slot_handle = getattr(slot, "handle", None)
    if callable(channels_getter) and slot_handle is not None:
        try:
            return channels_getter(slot_handle)
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return None

    return None


def get_action_fcurves(action, anim_data=None):
    import bpy

    if action is None:
        return []

    if bpy.app.version < (4, 3, 0):
        return list(getattr(action, "fcurves", ()))

    layers = getattr(action, "layers", None)
    if layers is None or len(layers) == 0:
        return []

    layer = getattr(layers, "active", None)
    if layer is None:
        layer = layers[0]

    strips = getattr(layer, "strips", None)
    if strips is None or len(strips) == 0:
        return []

    strip = getattr(strips, "active", None)
    if strip is None:
        strip = strips[0]

    slot = None
    if anim_data is not None:
        slot = getattr(anim_data, "action_slot", None)

    if slot is None:
        slots = getattr(action, "slots", None)
        if slots is not None:
            slot = getattr(slots, "active", None)
            if slot is None and len(slots) > 0:
                slot = slots[0]

    if slot is not None:
        channelbag = _get_action_channelbag(strip, slot)
        if channelbag is not None:
            return list(getattr(channelbag, "fcurves", ()))

    channelbags = getattr(strip, "channelbags", None)
    if channelbags is None or len(channelbags) == 0:
        return []

    return list(getattr(channelbags[0], "fcurves", ()))


def set_mesh_custom_normals(mesh, loop_normals):
    import bpy
    import array

    if bpy.app.version < (4, 1, 0):
        mesh.create_normals_split()

        for loop_index, normal in enumerate(loop_normals):
            mesh.loops[loop_index].normal = normal

        mesh.validate(clean_customdata=False)

        clnors = array.array('f', [0.0] * (len(mesh.loops) * 3))
        mesh.loops.foreach_get("normal", clnors)

        polygon_count = len(mesh.polygons)
        mesh.polygons.foreach_set("use_smooth", [True] * polygon_count)

        mesh.normals_split_custom_set(tuple(zip(*(iter(clnors),) * 3)))
        mesh.use_auto_smooth = True
        return

    mesh.validate(clean_customdata=False)

    polygon_count = len(mesh.polygons)
    mesh.polygons.foreach_set("use_smooth", [True] * polygon_count)

    loop_count = len(mesh.loops)
    normals = [tuple(normal) for normal in loop_normals[:loop_count]]
    if len(normals) < loop_count:
        normals.extend([(0.0, 0.0, 0.0)] * (loop_count - len(normals)))

    mesh.normals_split_custom_set(normals)


def prepare_mesh_loop_normals(mesh):
    import bpy

    if bpy.app.version < (4, 1, 0):
        if mesh.has_custom_normals:
            mesh.calc_normals_split()
        else:
            mesh.calc_normals()
        return

    mesh.update()


def get_mesh_loop_normal(mesh, loop_index):
    import bpy

    if bpy.app.version < (4, 1, 0):
        return mesh.loops[loop_index].normal.copy()

    corner_normals = getattr(mesh, "corner_normals", None)
    if corner_normals is not None and len(corner_normals) > loop_index:
        return corner_normals[loop_index].vector.copy()

    return mesh.loops[loop_index].normal.copy()


def calculate_unit_scale_factor(scene, apply_unit_scale=False):
    '''
    Calcualte the conversion factor to convert from
     Blender units (Usually 1 meter) to inches (CoD units).
    If no explicit unit system is set in the scene settings, we fallback to the
     global Blender-CoD scale units. If that option is disabled we use a 1:1
     scale factor to convert from Blender Units to Inches
     (Assuming 1 BU is 1 inch)
    '''
    if not apply_unit_scale:
        return 1.0

    if scene.unit_settings.system != 'NONE':
        return plugin_preferences.scale_length / 0.0254
    else:
        return scene.unit_settings.scale_length / 0.0254
