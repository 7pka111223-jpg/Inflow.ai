<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<!--
QDrainage peak-flow graduated-colour style (task 4.4).

Graduated fill for the catchments polygon layer, classed on one of the
results-to-layer join's "Q_<return_period>" peak-flow columns (see
qdrainage/gui/results_layer.py:q_field_name and
qdrainage/gui/results_join.py) -- the map showing which catchments produce
the largest peak flow for a chosen return period.

Which column: the classification attribute below is the literal placeholder
token "__Q_FIELD__" (qdrainage.gui.results_layer.QML_FIELD_PLACEHOLDER), NOT
a real field name -- which return period the user wants rendered is only
known at apply time, after a run has produced its Q_* columns, never at
ship time. qdrainage.gui.results_layer.substitute_qml_field(qml_text,
field_name) performs a plain text substitution of every occurrence of the
placeholder with the real column name (e.g. "Q_100") before the resulting
QML is handed to QgsVectorLayer.importNamedStyle()/loadNamedStyle(). That
substitution is pure and is genuinely unit tested
(tests/test_results_layer.py); applying the substituted style to a real
QGIS layer and confirming it renders a graduated map has NOT been done in
this environment (no QGIS available) and is deferred to task 6.3.

The five class breaks below (0-2, 2-4, 4-6, 6-8, 8-10+ m3/s) are an
illustrative placeholder range only, using QGIS's "Equal Interval" mode as
a starting point -- real peak flows for a given model will not generally
fall in that range, and a user is expected to reclassify (Layer Properties
-> Symbology -> Classify) against the actual data once the style is
applied. Kept deliberately minimal, one fill symbol per class, everything
else left at QGIS defaults (styleCategories="Symbology" only, as
flow_arrows.qml already established for this plugin), so there is as
little here as possible that could be wrong.
-->
<qgis styleCategories="Symbology" version="3.40.0">
  <renderer-v2 attr="__Q_FIELD__" type="graduatedSymbol" graduatedMethod="GraduatedColor" symbollevels="0" forceraster="0" enableorderby="0" referencescale="-1">
    <ranges>
      <range lower="0.000000000000000" upper="2.000000000000000" label="0 - 2 m3/s" render="true" symbol="0" uuid="{peak-flow-range-0001}"/>
      <range lower="2.000000000000000" upper="4.000000000000000" label="2 - 4 m3/s" render="true" symbol="1" uuid="{peak-flow-range-0002}"/>
      <range lower="4.000000000000000" upper="6.000000000000000" label="4 - 6 m3/s" render="true" symbol="2" uuid="{peak-flow-range-0003}"/>
      <range lower="6.000000000000000" upper="8.000000000000000" label="6 - 8 m3/s" render="true" symbol="3" uuid="{peak-flow-range-0004}"/>
      <range lower="8.000000000000000" upper="10.000000000000000" label="8 - 10 m3/s" render="true" symbol="4" uuid="{peak-flow-range-0005}"/>
    </ranges>
    <symbols>
      <symbol name="0" type="fill" alpha="1" clip_to_extent="1" force_rhr="0">
        <layer class="SimpleFill" enabled="1" locked="0" pass="0" id="{peak-flow-fill-0001}">
          <Option type="Map">
            <Option type="QString" name="color" value="255,247,236,255"/>
            <Option type="QString" name="outline_color" value="35,35,35,255"/>
            <Option type="QString" name="outline_style" value="solid"/>
            <Option type="QString" name="outline_width" value="0.26"/>
            <Option type="QString" name="outline_width_unit" value="MM"/>
            <Option type="QString" name="style" value="solid"/>
          </Option>
        </layer>
      </symbol>
      <symbol name="1" type="fill" alpha="1" clip_to_extent="1" force_rhr="0">
        <layer class="SimpleFill" enabled="1" locked="0" pass="0" id="{peak-flow-fill-0002}">
          <Option type="Map">
            <Option type="QString" name="color" value="254,217,166,255"/>
            <Option type="QString" name="outline_color" value="35,35,35,255"/>
            <Option type="QString" name="outline_style" value="solid"/>
            <Option type="QString" name="outline_width" value="0.26"/>
            <Option type="QString" name="outline_width_unit" value="MM"/>
            <Option type="QString" name="style" value="solid"/>
          </Option>
        </layer>
      </symbol>
      <symbol name="2" type="fill" alpha="1" clip_to_extent="1" force_rhr="0">
        <layer class="SimpleFill" enabled="1" locked="0" pass="0" id="{peak-flow-fill-0003}">
          <Option type="Map">
            <Option type="QString" name="color" value="253,141,60,255"/>
            <Option type="QString" name="outline_color" value="35,35,35,255"/>
            <Option type="QString" name="outline_style" value="solid"/>
            <Option type="QString" name="outline_width" value="0.26"/>
            <Option type="QString" name="outline_width_unit" value="MM"/>
            <Option type="QString" name="style" value="solid"/>
          </Option>
        </layer>
      </symbol>
      <symbol name="3" type="fill" alpha="1" clip_to_extent="1" force_rhr="0">
        <layer class="SimpleFill" enabled="1" locked="0" pass="0" id="{peak-flow-fill-0004}">
          <Option type="Map">
            <Option type="QString" name="color" value="230,85,13,255"/>
            <Option type="QString" name="outline_color" value="35,35,35,255"/>
            <Option type="QString" name="outline_style" value="solid"/>
            <Option type="QString" name="outline_width" value="0.26"/>
            <Option type="QString" name="outline_width_unit" value="MM"/>
            <Option type="QString" name="style" value="solid"/>
          </Option>
        </layer>
      </symbol>
      <symbol name="4" type="fill" alpha="1" clip_to_extent="1" force_rhr="0">
        <layer class="SimpleFill" enabled="1" locked="0" pass="0" id="{peak-flow-fill-0005}">
          <Option type="Map">
            <Option type="QString" name="color" value="166,54,3,255"/>
            <Option type="QString" name="outline_color" value="35,35,35,255"/>
            <Option type="QString" name="outline_style" value="solid"/>
            <Option type="QString" name="outline_width" value="0.26"/>
            <Option type="QString" name="outline_width_unit" value="MM"/>
            <Option type="QString" name="style" value="solid"/>
          </Option>
        </layer>
      </symbol>
    </symbols>
    <source-symbol>
      <symbol name="0" type="fill" alpha="1" clip_to_extent="1" force_rhr="0">
        <layer class="SimpleFill" enabled="1" locked="0" pass="0" id="{peak-flow-source-0001}">
          <Option type="Map">
            <Option type="QString" name="color" value="255,255,255,255"/>
            <Option type="QString" name="outline_color" value="35,35,35,255"/>
            <Option type="QString" name="outline_style" value="solid"/>
            <Option type="QString" name="outline_width" value="0.26"/>
            <Option type="QString" name="outline_width_unit" value="MM"/>
            <Option type="QString" name="style" value="solid"/>
          </Option>
        </layer>
      </symbol>
    </source-symbol>
    <colorramp type="gradient" name="[source]">
      <Option type="Map">
        <Option type="QString" name="color1" value="255,247,236,255"/>
        <Option type="QString" name="color2" value="127,39,4,255"/>
        <Option type="QString" name="direction" value="ccw"/>
        <Option type="QString" name="discrete" value="0"/>
        <Option type="QString" name="rampType" value="gradient"/>
        <Option type="QString" name="spec" value="rgb"/>
      </Option>
    </colorramp>
    <classificationMethod id="EqualInterval">
      <symmetricMode enabled="0" symmetrypoint="0" astride="0"/>
      <labelFormat trimtrailingzeroes="1" format=" %1 - %2 m3/s" decimalplaces="2"/>
      <parameters>
        <Option/>
      </parameters>
      <extraInformation/>
    </classificationMethod>
  </renderer-v2>
  <blendMode>0</blendMode>
  <featureBlendMode>0</featureBlendMode>
  <layerGeometryType>2</layerGeometryType>
</qgis>
