<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<!--
QDrainage flow-arrow point-layer style (task 3.3).

A single marker symbol using QGIS's built-in "Arrow" simple-marker shape,
with the marker's rotation angle bound as a DATA DEFINED property to the
"rotation" field the flow-arrow algorithm writes on every feature (see
qdrainage/provider/arrow_common.py:FlowArrow and
qdrainage/provider/flow_arrows.py).

"rotation" is in degrees clockwise from north
(qdrainage.terrain.D8_ROTATION_DEGREES), for a marker drawn pointing north
at rotation 0, and QGIS's own marker "angle" property is documented as
clockwise from north, so no sign flip or offset should be needed for the
arrow to point downslope. This has NOT been visually verified against a
running QGIS instance (none is available in this environment); task 6.3
must load this style on a real flow-arrow layer and confirm arrows visibly
point downslope, not 180 degrees reversed or mirrored.

Kept deliberately minimal: one symbol, one data defined property. Every
other style category (labels, diagram, 3D, and so on) is left at QGIS
defaults by omitting it from styleCategories, so there is as little here
as possible that could be wrong.
-->
<qgis styleCategories="Symbology" version="3.40.0">
  <renderer-v2 type="singleSymbol" symbollevels="0" forceraster="0" enableorderby="0" referencescale="-1">
    <symbols>
      <symbol name="0" type="marker" alpha="1" clip_to_extent="1" force_rhr="0" is_animated="0" frame_rate="10">
        <data_defined_properties>
          <Option type="Map">
            <Option type="QString" name="name" value=""/>
            <Option name="properties"/>
            <Option type="QString" name="type" value="collection"/>
          </Option>
        </data_defined_properties>
        <layer class="SimpleMarker" enabled="1" locked="0" pass="0" id="{flow-arrow-marker-0001}">
          <Option type="Map">
            <Option type="QString" name="angle" value="0"/>
            <Option type="QString" name="color" value="35,35,35,255"/>
            <Option type="QString" name="horizontal_anchor_point" value="1"/>
            <Option type="QString" name="joinstyle" value="bevel"/>
            <Option type="QString" name="name" value="arrow"/>
            <Option type="QString" name="offset" value="0,0"/>
            <Option type="QString" name="offset_map_unit_scale" value="3x:0,0,0,0,0,0"/>
            <Option type="QString" name="offset_unit" value="MM"/>
            <Option type="QString" name="outline_color" value="0,0,0,255"/>
            <Option type="QString" name="outline_style" value="solid"/>
            <Option type="QString" name="outline_width" value="0.2"/>
            <Option type="QString" name="outline_width_map_unit_scale" value="3x:0,0,0,0,0,0"/>
            <Option type="QString" name="outline_width_unit" value="MM"/>
            <Option type="QString" name="scale_method" value="diameter"/>
            <Option type="QString" name="size" value="4"/>
            <Option type="QString" name="size_map_unit_scale" value="3x:0,0,0,0,0,0"/>
            <Option type="QString" name="size_unit" value="MM"/>
            <Option type="QString" name="vertical_anchor_point" value="1"/>
          </Option>
          <data_defined_properties>
            <Option type="Map">
              <Option type="QString" name="name" value=""/>
              <Option name="properties">
                <Option type="Map" name="angle">
                  <Option type="bool" name="active" value="true"/>
                  <Option type="QString" name="field" value="rotation"/>
                  <Option type="int" name="type" value="2"/>
                </Option>
              </Option>
              <Option type="QString" name="type" value="collection"/>
            </Option>
          </data_defined_properties>
        </layer>
      </symbol>
    </symbols>
  </renderer-v2>
  <blendMode>0</blendMode>
  <featureBlendMode>0</featureBlendMode>
  <layerGeometryType>0</layerGeometryType>
</qgis>
