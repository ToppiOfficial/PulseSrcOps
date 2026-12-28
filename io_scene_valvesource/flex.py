#  Copyright (c) 2014 Tom Edwards contact@steamreview.org
#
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

import bpy, re
from . import datamodel, utils
from .utils import (get_id, getCorrectiveShapeSeparator, sanitize_string_for_delta,
                    sanitize_flex_expression_deltas, get_dme_corrective_delta_names,
                    get_dme_delta_name_map, get_dme_split_delta_map)


def reads_flex_rules(format_ver: int) -> bool:
    """Model 1 and 15 studiomdl ignore DmeFlexRules; SFM, Source 2, and Pulse compilers read them."""
    return format_ver >= 18


def driving_rules(delta_name: str, raw_to_ctrl: dict, dominations: list, sep: str,
                  resource_compiler: bool = False) -> list[dict]:
    """Build expression rules matching Source 1 compiler behavior for morphs without explicit rules.
    Resource Compiler splits rules that read stereo inputs into sides itself."""
    parts = [delta_name] if delta_name in raw_to_ctrl else delta_name.split(sep)
    if not all(part in raw_to_ctrl for part in parts):
        return []
    drivers = [raw_to_ctrl[part] for part in parts]
    names = {value.casefold() for value in (delta_name, *parts)}
    ctrl_by_name = {item['name']: item for item in raw_to_ctrl.values()}
    active_doms = [
        [ctrl_by_name[key] for key in keys]
        for keys, suppressed in dominations
        if names.issuperset(suppressed) and ctrl_by_name.keys() >= set(keys)
    ]

    def product(items, side):
        return '*'.join(side + item['name'] if item['stereo'] else item['name'] for item in items)

    if resource_compiler:
        sides = (('', ''),)
    elif any(item['stereo'] for item in drivers):
        sides = (('L', 'left_'), ('R', 'right_'))
    else:
        sides = (('', 'left_'),)

    return [
        {
            'name': delta_name + suffix,
            'kind': 'EXPRESSION',
            'expression': '*'.join([
                product(drivers, side),
                *(f'(1 - {product(items, side)})' for items in active_doms),
            ]),
        }
        for suffix, side in sides
    ]


def whole_stereo_reads(rules: list[dict], stereo_ctrls: set[str], raw_ctrl_deltas: set[str],
                       morph_names: list[str], raw_to_ctrl: dict, sep: str) -> list[tuple[int, str]]:
    """Return (rule_index, message) for rules reading a stereo morph that Resource Compiler splits."""
    reads = [re.findall(r'%(\w+)', rule['expression']) for rule in rules]
    uses_stereo = [
        not stereo_ctrls.isdisjoint(re.findall(r'\w+', re.sub(r'%(\w+)', ' ', rule['expression']).casefold()))
        for rule in rules
    ]
    own: dict[str, bool] = {}
    for rule, split in zip(rules, uses_stereo):
        key = rule['name'].casefold()
        own[key] = own.get(key, False) or split
    named = own.keys() | {name.casefold() for names in reads for name in names}
    morphs = {morph.casefold(): morph for morph in morph_names}
    result = []
    for pos, names in enumerate(reads):
        for name in dict.fromkeys(names):
            key = name.casefold()
            if key not in morphs:
                continue
            if key in own:
                if own[key] and not uses_stereo[pos]:
                    result.append((
                        pos,
                        f"Source 2's compiler can crash on %{name}, because its rule uses a stereo input. "
                        "Repeat that rule's expression here instead",
                    ))
                continue
            halves = {key + 'l', key + 'r'} & named and len(driving_rules(morphs[key], raw_to_ctrl, [], sep)) > 1
            if halves or (key in raw_ctrl_deltas and not uses_stereo[pos]):
                result.append((
                    pos,
                    f"Source 2's compiler cannot read the stereo morph %{name} as a whole and can crash. "
                    f"Use %{name}L and %{name}R instead",
                ))
    return result


def collect_dme_auto_splits(objects, format_ver: int, compiler: int) -> dict[int, set[str]]:
    """On Resource Compiler/ModelDoc, find unsplit stereo morphs whose L/R halves are referenced in rules."""
    if compiler < utils.Compiler.RESOURCECOMPILER:
        return {}
    sep = getCorrectiveShapeSeparator()
    own_names: set[str] = set()
    read_names: set[str] = set()
    raw_to_ctrl: dict[str, dict] = {}
    for ob in objects:
        if getattr(getattr(ob, 'vs', None), 'flex_controller_mode', 'DME') != 'DME':
            continue
        delta_map = get_dme_delta_name_map(ob)
        for fc in ob.vs.dme_flexcontrollers:
            cname = (fc.controller_name or '').strip()
            if not cname:
                continue
            raw = delta_map.get(fc.shapekey, sanitize_string_for_delta(fc.shapekey)) if fc.shapekey else ''
            if raw:
                raw_to_ctrl[raw] = {'name': cname, 'stereo': bool(fc.stereo)}
        for rule in ob.vs.dme_flex_rules:
            if rule.rule_type in ('DOMINATION', 'CORRECTIVE') or not rule.name:
                continue
            rname = delta_map.get(rule.name, sanitize_string_for_delta(rule.name))
            own_names.add(rname.casefold())
            if rule.rule_type == 'EXPRESSION' and rule.expression:
                sanitized_expr = sanitize_flex_expression_deltas(rule.expression.strip(), delta_map)
                read_names.update(n.casefold() for n in re.findall(r'%(\w+)', sanitized_expr))

    addressed = own_names | read_names
    if not addressed:
        return {}
    result: dict[int, set[str]] = {}
    for ob in objects:
        if getattr(getattr(ob, 'vs', None), 'flex_controller_mode', 'DME') != 'DME':
            continue
        sk = ob.data.shape_keys if ob.data and hasattr(ob.data, 'shape_keys') else None
        if not sk:
            continue
        delta_map = get_dme_delta_name_map(ob)
        split_map = get_dme_split_delta_map(ob)
        correctives = get_dme_corrective_delta_names(ob)
        morph_deltas = {
            (kb.name if kb.name in correctives else delta_map.get(kb.name, sanitize_string_for_delta(kb.name))).casefold()
            for kb in sk.key_blocks[1:]
        }
        ob_splits: set[str] = set()
        for kb in sk.key_blocks[1:]:
            if kb.name in split_map:
                continue
            dname = kb.name if kb.name in correctives else delta_map.get(kb.name, sanitize_string_for_delta(kb.name))
            key = dname.casefold()
            if key in own_names:
                continue
            sides = {key + 'l', key + 'r'}
            if (sides & addressed) and not (sides & morph_deltas) and len(driving_rules(dname, raw_to_ctrl, [], sep)) > 1:
                ob_splits.add(kb.name)
        if ob_splits:
            result[ob.session_uid] = ob_splits
    return result


class DmxWriteFlexControllers(bpy.types.Operator):
    bl_idname = "export_scene.dmx_flex_controller"
    bl_label = get_id("gen_block")
    bl_description = get_id("gen_block_tip")
    bl_options = {'UNDO','INTERNAL'}
    
    @classmethod
    def poll(cls, context):
        return utils.hasShapes(context.object, valid_only=False)
    
    @classmethod
    def make_controllers(cls, id, *, format_ver=None, compiler=None, mesh_entries=None, warnings=None):
        dm = datamodel.DataModel("model", 1)

        objects = []
        shapes = set()
        seen_controller_names = set()
        seen_rule_names = {}
        seen_dom_rules = set()

        if type(id) == bpy.types.Collection:
            objects.extend([ob for ob in id.objects if ob.data and ob.type in utils.shape_types and ob.data.shape_keys])
        else:
            objects.append(id)

        name = "flex_{}".format(id.name)
        root = dm.add_element(name, id=name)
        DmeCombinationOperator = dm.add_element("combinationOperator", "DmeCombinationOperator", id=id.name + "controllers")
        root["combinationOperator"] = DmeCombinationOperator
        controls = DmeCombinationOperator["controls"] = datamodel.make_array([], datamodel.Element)
        dom_array = DmeCombinationOperator["dominators"] = datamodel.make_array([], datamodel.Element)
        targets = DmeCombinationOperator["targets"] = datamodel.make_array([], datamodel.Element)

        def createController(namespace, ctrl_name, deltas, shape_key=None, flexcontroller=None,
                             normalize_shapekeys=False, flex_min=0.0, flex_max=1.0):
            if flexcontroller is not None:
                shapekey_name, eyelid, stereo, raw_delta_name, controller_name, flextype = flexcontroller
                raw_control_names = [raw_delta_name] if raw_delta_name else []
            else:
                controller_name = ctrl_name
                eyelid = False
                stereo = False
                flextype = "default"
                raw_control_names = deltas

            DmeCombinationInputControl = dm.add_element(
                controller_name, "DmeCombinationInputControl", id=namespace + controller_name + "inputcontrol"
            )
            controls.append(DmeCombinationInputControl)

            DmeCombinationInputControl["rawControlNames"] = datamodel.make_array(raw_control_names, str)
            DmeCombinationInputControl["stereo"] = bool(stereo)
            DmeCombinationInputControl["eyelid"] = bool(eyelid)
            DmeCombinationInputControl["flexgroup"] = flextype.lower()

            DmeCombinationInputControl["flexMin"] = float(flex_min)
            DmeCombinationInputControl["flexMax"] = float(flex_max)

        def append_rule_elem(ob_name, rule_deltas, rule_weights, rule_data):
            r_name = rule_data['name']
            r_type = rule_data['kind']
            if r_type == 'PASSTHROUGH':
                rule_elem = dm.add_element(r_name, "DmeFlexRulePassThrough", id=ob_name + r_name + "passthrough")
                rule_elem["result"] = 0.0
            elif r_type == 'EXPRESSION':
                rule_elem = dm.add_element(r_name, "DmeFlexRuleExpression", id=ob_name + r_name + "expression")
                rule_elem["result"] = 0.0
                rule_elem["expr"] = rule_data['expression']
            else:
                rule_elem = dm.add_element(r_name, "DmeFlexRuleLocalVar", id=ob_name + r_name + "localvar")
                rule_elem["result"] = 0.0
            rule_deltas.append(rule_elem)
            rule_weights.append(datamodel.Vector2([0.0, 0.0]))

        # Export-time path with mesh bindings: emit driving rules so morphs keep working alongside rules.
        if mesh_entries is not None:
            warn_list = warnings if warnings is not None else []
            has_dme = any(getattr(getattr(ob, 'vs', None), 'flex_controller_mode', 'DME') == 'DME'
                          for ob, *_ in mesh_entries)
            if has_dme:
                sep = getCorrectiveShapeSeparator()
                resource_compiler = compiler is not None and compiler >= utils.Compiler.RESOURCECOMPILER
                raw_to_ctrl: dict[str, dict] = {}
                ctrl_defs: list[dict] = []
                dominations: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
                per_mesh_rules: list[tuple] = []
                all_own_rules: list[dict] = []
                all_emitted: list[str] = []

                for ob, dme_mesh, emitted_names, split_originals in mesh_entries:
                    mode = getattr(getattr(ob, 'vs', None), 'flex_controller_mode', 'DME')
                    if mode != 'DME':
                        per_mesh_rules.append((ob, dme_mesh, [], [], emitted_names, split_originals))
                        continue
                    all_emitted.extend(emitted_names)
                    corrective_names = get_dme_corrective_delta_names(ob)
                    delta_name_map = get_dme_delta_name_map(ob)

                    for fc in ob.vs.dme_flexcontrollers:
                        if not fc.controller_name or not fc.controller_name.strip():
                            continue
                        cname = fc.controller_name
                        shapekey_ref = fc.shapekey or ''
                        if shapekey_ref in corrective_names:
                            raw = shapekey_ref
                        elif shapekey_ref:
                            raw = delta_name_map.get(shapekey_ref, sanitize_string_for_delta(shapekey_ref))
                        else:
                            raw = ''
                        if cname.lower() in seen_controller_names:
                            print(f"- Skipping duplicate flex controller '{cname}' on '{ob.name}' (already defined by another mesh)")
                            continue
                        seen_controller_names.add(cname.lower())
                        ctrl_info = {
                            'name': cname,
                            'raw': raw,
                            'stereo': bool(fc.stereo),
                            'eyelid': bool(fc.eyelid),
                            'flexgroup': fc.resolved_flexgroup(),
                            'flex_min': float(fc.flex_min),
                            'flex_max': float(fc.flex_max),
                            'ob_name': ob.name,
                        }
                        ctrl_defs.append(ctrl_info)
                        if raw:
                            raw_to_ctrl.setdefault(raw, ctrl_info)
                        shape = ob.data.shape_keys.key_blocks.get(fc.shapekey) if (ob.data.shape_keys and fc.shapekey) else None
                        if shape:
                            shapes.add(shape.name)

                    for rule in ob.vs.dme_flex_rules:
                        if rule.rule_type != 'DOMINATION':
                            continue
                        d_names = [n.strip() for n in rule.dominator_names.split(',') if n.strip()]
                        s_names = [delta_name_map.get(n.strip(), sanitize_string_for_delta(n.strip()))
                                   for n in rule.suppressed_names.split(',') if n.strip()]
                        if not d_names or not s_names:
                            continue
                        dom_key = (tuple(n.lower() for n in d_names), tuple(n.lower() for n in s_names))
                        if dom_key in seen_dom_rules:
                            continue
                        seen_dom_rules.add(dom_key)
                        dominations.append((tuple(d_names), tuple(n.casefold() for n in s_names)))
                        dom_elem = dm.add_element(
                            "", "DmeCombinationDominationRule",
                            id=ob.name + rule.dominator_names + rule.suppressed_names + "dom",
                        )
                        dom_elem["dominators"] = datamodel.make_array(d_names, str)
                        dom_elem["suppressed"] = datamodel.make_array(s_names, str)
                        dom_array.append(dom_elem)

                    non_dom = [r for r in ob.vs.dme_flex_rules if r.rule_type not in ('DOMINATION', 'CORRECTIVE') and r.name]
                    if non_dom and format_ver is not None and not reads_flex_rules(format_ver):
                        warn_list.append(get_id("exporter_warn_flex_rules_ignored", True).format(format_ver, ob.name))
                    own_list = []
                    for rule in non_dom:
                        delta_name = delta_name_map.get(rule.name, sanitize_string_for_delta(rule.name))
                        rule_key = (rule.rule_type == 'LOCALVAR', delta_name.lower())
                        rule_sig = sanitize_flex_expression_deltas(rule.expression.strip(), delta_name_map) \
                            if rule.rule_type == 'EXPRESSION' else ''
                        if rule_key in seen_rule_names:
                            if seen_rule_names[rule_key] != rule_sig:
                                print(f"- WARNING: flex rule '{delta_name}' on '{ob.name}' clashes with a different rule of the same name on an earlier mesh; keeping the first. Rename one of them.")
                            continue
                        seen_rule_names[rule_key] = rule_sig
                        rdata = {'name': delta_name, 'kind': rule.rule_type, 'expression': rule_sig}
                        own_list.append(rdata)
                        all_own_rules.append({'ob_name': ob.name, **rdata})
                    per_mesh_rules.append((ob, dme_mesh, own_list, [], emitted_names, split_originals))

                own_lc = {r['name'].casefold() for r in all_own_rules}
                read_lc = {n.casefold() for r in all_own_rules for n in re.findall(r'%(\w+)', r['expression'])}
                stereo_ctrls = {c['name'].casefold() for c in ctrl_defs if c['stereo']}
                raw_ctrl_deltas = {c['raw'].casefold() for c in ctrl_defs if c['stereo'] and c['raw']}
                rules_only = bool(own_lc) and not resource_compiler and (format_ver is None or reads_flex_rules(format_ver))

                if resource_compiler and all_own_rules:
                    for pos, msg in whole_stereo_reads(all_own_rules, stereo_ctrls, raw_ctrl_deltas, all_emitted, raw_to_ctrl, sep):
                        r = all_own_rules[pos]
                        warn_list.append(f"{r['ob_name']}: rule '{r['name']}': {msg}")

                if own_lc or resource_compiler:
                    written = set(own_lc)
                    for ob, dme_mesh, own_list, added_list, emitted_names, split_originals in per_mesh_rules:
                        if getattr(getattr(ob, 'vs', None), 'flex_controller_mode', 'DME') != 'DME':
                            continue
                        for dname in list(emitted_names) + list(split_originals):
                            key = dname.casefold()
                            if key in written:
                                continue
                            is_auto_split = dname in split_originals
                            gen = driving_rules(dname, raw_to_ctrl, dominations, sep,
                                                resource_compiler and not is_auto_split)
                            if resource_compiler and not is_auto_split and gen:
                                expr = gen[0]['expression']
                                sided = not stereo_ctrls.isdisjoint(w.casefold() for w in re.findall(r'\w+', expr))
                                sides = {key + 'l', key + 'r'}
                                if expr.casefold() == key or (sided and (key in read_lc or sides & own_lc)):
                                    continue
                            for g in gen:
                                if g['name'].casefold() not in written:
                                    added_list.append(g)
                                    written.add(g['name'].casefold())

                # SFM hides stereo sides on rule models; Resource Compiler hides sides read directly in rules.
                expr_words = {
                    w.casefold()
                    for _, _, own_list, added_list, _, _ in per_mesh_rules
                    for r in (*own_list, *added_list)
                    for w in re.findall(r'\w+', r['expression'])
                }
                existing_ctrl_names = {c['name'] for c in ctrl_defs}
                for c in ctrl_defs:
                    ctrl = dm.add_element(c['name'], "DmeCombinationInputControl",
                                          id=c['ob_name'] + c['name'] + "inputcontrol")
                    controls.append(ctrl)
                    ctrl["rawControlNames"] = datamodel.make_array([c['raw']] if c['raw'] else [], str)
                    ctrl["stereo"] = c['stereo']
                    ctrl["eyelid"] = c['eyelid']
                    ctrl["flexgroup"] = c['flexgroup']
                    ctrl["flexMin"] = c['flex_min']
                    ctrl["flexMax"] = c['flex_max']

                for c in ctrl_defs:
                    if not c['stereo']:
                        continue
                    for side in ('right_', 'left_'):
                        sname = side + c['name']
                        if sname in existing_ctrl_names:
                            continue
                        if (rules_only and format_ver == 18) or (resource_compiler and sname.casefold() in expr_words):
                            existing_ctrl_names.add(sname)
                            ctrl = dm.add_element(sname, "DmeCombinationInputControl",
                                                  id=c['ob_name'] + sname + "inputcontrol")
                            controls.append(ctrl)
                            ctrl["rawControlNames"] = datamodel.make_array([], str)
                            ctrl["stereo"] = False
                            ctrl["eyelid"] = False
                            ctrl["flexgroup"] = c['flexgroup']
                            ctrl["flexMin"] = c['flex_min']
                            ctrl["flexMax"] = c['flex_max']

                for ob, dme_mesh, own_list, added_list, emitted_names, _ in per_mesh_rules:
                    combined = added_list + own_list
                    if combined:
                        flex_rules_elem = dm.add_element("flexRules", "DmeFlexRules", id=ob.name + "flexrules")
                        rule_deltas = flex_rules_elem["deltaStates"] = datamodel.make_array([], datamodel.Element)
                        rule_weights = flex_rules_elem["deltaStateWeights"] = datamodel.make_array([], datamodel.Vector2)
                        flex_rules_elem["target"] = dme_mesh
                        for rdata in combined:
                            append_rule_elem(ob.name, rule_deltas, rule_weights, rdata)
                        targets.append(flex_rules_elem)
                    elif emitted_names and not rules_only:
                        targets.append(dme_mesh)

                for vca in id.vs.vertex_animations:
                    createController(id.name, vca.name, ["{}-{}".format(vca.name, i) for i in range(vca.end - vca.start)])

                controlValues = DmeCombinationOperator["controlValues"] = datamodel.make_array([[0.0, 0.0, 0.5]] * len(controls), datamodel.Vector3)
                DmeCombinationOperator["controlValuesLagged"] = datamodel.make_array(controlValues, datamodel.Vector3)
                DmeCombinationOperator["usesLaggedValues"] = False
                return dm

        for ob in objects:
            normalize = ob.data.vs.normalize_shapekeys if ob.data.shape_keys else False

            if ob.vs.flex_controller_mode == 'DME':
                corrective_names = get_dme_corrective_delta_names(ob)
                delta_name_map = get_dme_delta_name_map(ob)

                for fc in ob.vs.dme_flexcontrollers:
                    if not fc.controller_name or not fc.controller_name.strip():
                        continue
                    if fc.controller_name.lower() in seen_controller_names:
                        print(f"- Skipping duplicate flex controller '{fc.controller_name}' on '{ob.name}' (already defined by another mesh)")
                        continue
                    seen_controller_names.add(fc.controller_name.lower())
                    shape = ob.data.shape_keys.key_blocks.get(fc.shapekey) if (ob.data.shape_keys and fc.shapekey) else None
                    ctrl = dm.add_element(fc.controller_name, "DmeCombinationInputControl",
                                         id=ob.name + fc.controller_name + "inputcontrol")
                    controls.append(ctrl)
                    shapekey_ref = fc.shapekey or ''
                    if shapekey_ref in corrective_names:
                        raw = shapekey_ref
                    elif shapekey_ref:
                        raw = delta_name_map.get(shapekey_ref, sanitize_string_for_delta(shapekey_ref))
                    else:
                        raw = ''
                    ctrl["rawControlNames"] = datamodel.make_array([raw] if raw else [], str)
                    ctrl["stereo"]   = bool(fc.stereo)
                    ctrl["eyelid"]   = bool(fc.eyelid)
                    ctrl["flexgroup"] = fc.resolved_flexgroup()
                    ctrl["flexMin"]  = float(fc.flex_min)
                    ctrl["flexMax"]  = float(fc.flex_max)
                    if shape:
                        shapes.add(shape.name)

                for rule in ob.vs.dme_flex_rules:
                    if rule.rule_type != 'DOMINATION':
                        continue
                    d_names = [n.strip() for n in rule.dominator_names.split(',') if n.strip()]
                    s_names = [delta_name_map.get(n.strip(), sanitize_string_for_delta(n.strip())) for n in rule.suppressed_names.split(',') if n.strip()]
                    if not d_names or not s_names:
                        continue
                    dom_key = (tuple(n.lower() for n in d_names), tuple(n.lower() for n in s_names))
                    if dom_key in seen_dom_rules:
                        continue
                    seen_dom_rules.add(dom_key)
                    dom_elem = dm.add_element("", "DmeCombinationDominationRule",
                                             id=ob.name + rule.dominator_names + rule.suppressed_names + "dom")
                    dom_elem["dominators"] = datamodel.make_array(d_names, str)
                    dom_elem["suppressed"] = datamodel.make_array(s_names, str)
                    dom_array.append(dom_elem)

                non_dom = [r for r in ob.vs.dme_flex_rules if r.rule_type not in ('DOMINATION', 'CORRECTIVE') and r.name]
                if non_dom:
                    flex_rules_elem = None
                    for rule in non_dom:
                        delta_name = delta_name_map.get(rule.name, sanitize_string_for_delta(rule.name))
                        rule_key = (rule.rule_type == 'LOCALVAR', delta_name.lower())
                        rule_sig = sanitize_flex_expression_deltas(rule.expression.strip(), delta_name_map) \
                            if rule.rule_type == 'EXPRESSION' else ''
                        if rule_key in seen_rule_names:
                            if seen_rule_names[rule_key] != rule_sig:
                                print(f"- WARNING: flex rule '{delta_name}' on '{ob.name}' clashes with a different rule of the same name on an earlier mesh; keeping the first. Rename one of them.")
                            continue
                        seen_rule_names[rule_key] = rule_sig

                        if flex_rules_elem is None:
                            flex_rules_elem = dm.add_element("flexRules", "DmeFlexRules",
                                                             id=ob.name + "flexrules")
                            rule_deltas  = flex_rules_elem["deltaStates"]      = datamodel.make_array([], datamodel.Element)
                            rule_weights = flex_rules_elem["deltaStateWeights"] = datamodel.make_array([], datamodel.Vector2)
                            targets.append(flex_rules_elem)

                        append_rule_elem(ob.name, rule_deltas, rule_weights,
                                         {'name': delta_name, 'kind': rule.rule_type, 'expression': rule_sig})

            else:
                if not ob.data.shape_keys:
                    continue

                corrective_separator = getCorrectiveShapeSeparator()
                for shape in ob.data.shape_keys.key_blocks[1:]:
                    if corrective_separator in shape.name or shape.name in shapes:
                        continue

                    createController(ob.name, shape.name, [shape.name], shape_key=shape, flexcontroller=None, normalize_shapekeys=normalize)
                    shapes.add(shape.name)

        for vca in id.vs.vertex_animations:
            createController(id.name, vca.name, ["{}-{}".format(vca.name,i) for i in range(vca.end - vca.start)])

        controlValues = DmeCombinationOperator["controlValues"] = datamodel.make_array( [ [0.0,0.0,0.5] ] * len(controls), datamodel.Vector3)
        DmeCombinationOperator["controlValuesLagged"] = datamodel.make_array( controlValues, datamodel.Vector3)
        DmeCombinationOperator["usesLaggedValues"] = False

        return dm

    def execute(self, context) -> set:
        utils.State.update_scene()

        id = context.object
        dm = self.make_controllers(id)

        text_name = dm.root.name  # e.g. "flex_<ObjectName>"

        # Check if a text block already exists
        if text_name in bpy.data.texts:
            text = bpy.data.texts[text_name]
            text.clear()  # clear previous contents
        else:
            text = bpy.data.texts.new(text_name)

        # Write DMX contents
        text.from_string(dm.echo("keyvalues2", 1))

        # Save to file if flex_controller_source points to a path
        if id.vs.flex_controller_source and id.vs.flex_controller_source.endswith(".dmx"):
            filepath = bpy.path.abspath(id.vs.flex_controller_source)
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(dm.echo("keyvalues2", 1))
        else:
            # Store reference to text block if no file is set
            id.vs.flex_controller_source = text.name

        self.report({'INFO'}, get_id("gen_block_success", True).format(text.name))
        return {'FINISHED'}

class ActiveDependencyShapes(bpy.types.Operator):
    bl_idname = "object.shape_key_activate_dependents"
    bl_label = get_id("activate_dep_shapes")
    bl_description = get_id("activate_dep_shapes_tip")
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.active_object and context.active_object.active_shape_key and context.active_object.active_shape_key.name.find(getCorrectiveShapeSeparator()) != -1

    def execute(self, context):
        context.active_object.show_only_shape_key = False
        active_key = context.active_object.active_shape_key		
        subkeys = set(getCorrectiveShapeKeyDrivers(active_key) or active_key.name.split(getCorrectiveShapeSeparator()))
        num_activated = 0
        for key in context.active_object.data.shape_keys.key_blocks:
            if key == active_key or set(key.name.split(getCorrectiveShapeSeparator())) <= subkeys:
                key.value = 1
                num_activated += 1
            else:
                key.value = 0
        self.report({'INFO'},get_id("activate_dep_shapes_success", True).format(num_activated - 1))
        return {'FINISHED'}

class AddCorrectiveShapeDrivers(bpy.types.Operator):
    bl_idname = "object.sourcetools_generate_corrective_drivers"
    bl_label = get_id("gen_drivers")
    bl_description = get_id("gen_drivers_tip")
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.active_object and context.active_object.active_shape_key

    def execute(self, context):
        keys = context.active_object.data.shape_keys
        for key in keys.key_blocks:
            subkeys = getCorrectiveShapeKeyDrivers(key) or []
            if key.name.find(getCorrectiveShapeSeparator()) != -1:
                name_subkeys = [subkey for subkey in key.name.split(getCorrectiveShapeSeparator()) if subkey in keys.key_blocks]
                subkeys = set([*subkeys, *name_subkeys])
            if subkeys:
                sorted = list(subkeys)
                sorted.sort()
                self.addDrivers(key, sorted)
        return {'FINISHED'}

    @classmethod
    def addDrivers(cls, key, driver_names):
        key.driver_remove("value")
        fcurve = key.driver_add("value")
        while fcurve.modifiers:  # older Blender adds a default Generator, 5.2 adds none
            fcurve.modifiers.remove(fcurve.modifiers[0])
        fcurve.driver.type = 'MIN'
        for driver_key in driver_names:
            var = fcurve.driver.variables.new()
            var.name = driver_key
            var.targets[0].id_type = 'KEY'
            var.targets[0].id = key.id_data
            var.targets[0].data_path = "key_blocks[\"{}\"].value".format(driver_key)

class RenameShapesToMatchCorrectiveDrivers(bpy.types.Operator):
    bl_idname = "object.sourcetools_rename_to_corrective_drivers"
    bl_label = get_id("apply_drivers")
    bl_description = get_id("apply_drivers_tip")
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.active_object and context.active_object.active_shape_key

    def execute(self, context):
        renamed = 0
        for key in context.active_object.data.shape_keys.key_blocks:
            driver_shapes = getCorrectiveShapeKeyDrivers(key)
            if driver_shapes:
                generated_name = getCorrectiveShapeSeparator().join(driver_shapes)
                if key.name != generated_name:
                    key.name = generated_name
                    renamed += 1

        self.report({'INFO'},get_id("apply_drivers_success", True).format(renamed))
        return {'FINISHED'}

class InsertUUID(bpy.types.Operator):
    bl_idname = "text.insert_uuid"
    bl_label = get_id("insert_uuid")
    bl_description = get_id("insert_uuid_tip")

    @classmethod
    def poll(cls,context):
        return context.space_data.type == 'TEXT_EDITOR' and context.space_data.text

    def execute(self,context):
        text = context.space_data.text
        line = text.current_line
        if 0 and len(line.body) >= 36: # 2.69 https://developer.blender.org/T38386
            sel_range = [max(0,text.current_character - 36),min(len(line.body),text.current_character + 36)]
            sel_range.sort()

            m = re.search(r"[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}",line.body[sel_range[0]:sel_range[1]],re.I)
            if m:
                line.body = line.body[:m.start()] + str(datamodel.uuid.uuid4()) + line.body[m.end():]
                return {'FINISHED'}
        
        text.write(str(datamodel.uuid.uuid4()))
        return {'FINISHED'}

class InvalidDriverError(LookupError):
    def __init__(self, key, target_key):
        LookupError(self, "Shape key '{}' has an invalid corrective driver targeting key '{}'".format(key, target_key))
        self.key = key
        self.target_key = target_key

def getCorrectiveShapeKeyDrivers(shape_key, raise_on_invalid = False):
    owner = shape_key.id_data
    drivers = owner.animation_data.drivers if owner.animation_data else None
    if not drivers: return None

    def shapeName(path):
        m = re.match(r'key_blocks\["(.*?)"\].value', path)
        return m[1] if m else None

    fcurve = next((fc for fc in drivers if shapeName(fc.data_path) == shape_key.name), None)
    if not fcurve or not fcurve.driver or not fcurve.driver.type == 'MIN': return None

    keys = []
    for variable in (v for v in fcurve.driver.variables if v.type == 'SINGLE_PROP' and v.id_data == owner and v.targets):
        target_key = shapeName(variable.targets[0].data_path)
        if target_key:
            if raise_on_invalid and not variable.is_valid:
                raise InvalidDriverError(shape_key, target_key)
            keys.append(target_key)

    return keys
