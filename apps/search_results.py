# Copyright 2019-2025 AstroLab Software
# Author: Julien Peloton
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""All functionalities for displaying results on the search page"""

import io
import urllib

import dash
import dash_bootstrap_components as dbc
import dash_mantine_components as dmc
import numpy as np
import pandas as pd
from dash import (
    ALL,
    MATCH,
    Input,
    Output,
    State,
    clientside_callback,
    dash_table,
    dcc,
    html,
    no_update,
)
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify

from app import app
from apps.api import request_api
from apps.cards import card_search_result
from apps.configuration import extract_configuration
from apps.dataclasses import simbad_types
from apps.helpers import help_popover, msg_info
from apps.parse import parse_query
from apps.plotting import CONFIG_PLOT, draw_cutouts_quickview, draw_lightcurve_preview
from apps.utils import (
    class_colors,
    is_row_static_or_moving,
    isoify_time,
    markdownify_objectid,
    flux_to_mag,
)
from astropy.time import Time


def display_table_results(table, endpoint):
    """Display explorer results in the form of a table with a dropdown menu on top to insert more data columns.

    The dropdown menu options are taken from the client schema (Rubin & Fink). It also
    contains other derived fields from the portal (fink_additional_fields).

    Parameters
    ----------
    table: dash_table.DataTable
        Dash DataTable containing the results. Can be empty.
    endpoint: str
        Endpoint name

    Returns
    -------
    out: list of objects
        The list of objects contain:
          1. A dropdown menu to add new columns in the table
          2. Table of results
        The dropdown is shown only if the table is non-empty.
    """
    data = request_api(
        "/api/v1/schema", method="POST", json={"endpoint": endpoint}, output="json"
    )

    fink_fields = ["f:" + i for i in data["Fink science module outputs (f:)"].keys()]
    rubin_fields = ["r:" + i for i in data["LSST original fields (r:)"].keys()]

    dropdown = dcc.Dropdown(
        id="field-dropdown2",
        options=[
            {"label": "Fink science module outputs", "disabled": True, "value": "None"},
            *[{"label": field, "value": field} for field in fink_fields],
            # {"label": "Fink additional values", "disabled": True, "value": "None"},
            # *[{"label": field, "value": field} for field in fink_additional_fields],
            {
                "label": f"Original Rubin fields ({endpoint})",
                "disabled": True,
                "value": "None",
            },
            *[{"label": field, "value": field} for field in rubin_fields],
        ],
        searchable=True,
        clearable=True,
        placeholder="Add more fields to the table",
    )

    results = [
        dbc.Row(
            [
                dbc.Col(dropdown, lg=5, md=6),
            ],
            align="center",
            justify="start",
            className="mb-2",
        ),
        table,
    ]

    return [
        html.Div(
            results,
            className="results-inner bg-opaque-100 rounded mb-4 p-2 border shadow",
            style={"overflow": "visible"},
        )
    ]


def display_cards_results(pdf, page_size=10):
    results_ = [
        # Data storage
        dcc.Store(
            id="results_store",
            storage_type="memory",
            data=pdf.to_json(),
        ),
        dcc.Store(
            id="results_page_size_store",
            storage_type="memory",
            data=str(page_size),
        ),
        # For Aladin
        dcc.Store(
            id="result_table",
            storage_type="memory",
            data=pdf.to_dict("records"),
        ),
        # Actual display of results
        html.Div(id="results_paginated"),
    ]

    npages = int(np.ceil(len(pdf.index) / page_size))
    results_ += [
        dmc.Space(h=10),
        dmc.Group(
            dmc.Pagination(
                id="results_pagination",
                value=1,
                total=npages,
                siblings=1,
                withControls=True,
                withEdges=True,
            ),
            align="center",
            justify="center",
            className="d-none" if npages == 1 else "",
        ),
        dmc.Space(h=20),
    ]

    return results_


@app.callback(
    Output("aladin-lite-div-skymap", "run"),
    [
        Input("result_table", "data"),
        Input("result_table", "columns"),
        Input("modal_skymap", "is_open"),
    ],
    background=True,
)
def display_skymap(data, columns, is_open):
    """Display explorer result on a sky map (Aladin lite). Limited to 1000 sources total.

    TODO: image is not displayed correctly the first time

    the default parameters are:
        * PanSTARRS colors
        * FoV = 360 deg
        * Fink alerts overlayed

    Callbacks
    ----------
    Input: takes the validation flag (0: no results, 1: results) and table data
    Output: Display a sky image around the alert position from aladin.
    """
    if not is_open:
        return no_update

    if len(data) == 0:
        return ""

    if len(data) > 1000:
        # Silently limit the size of list we display
        data = data[:1000]

    pdf = pd.DataFrame(data)

    link = '<a target="_blank" href="{}/{}">{}</a>'
    config_args = extract_configuration("config.yaml")

    # Determine if sso or not
    # FIXME: refactor this piece of code because it appears in multiple places
    row = pdf.head(1).to_dict(orient="records")[0]
    _, is_sso = is_row_static_or_moving(row)

    if is_sso:
        label = "MPC designation"
        # get data for all sso sources and overwrite
        endpoint = "/api/v1/sso"
        columns = "r:ra,r:dec,r:midpointMjdTai,r:diaSourceId,r:packed_primary_provisional_designation"
        # FIXME: row["r:packed_primary_provisional_designation"] is not enough if multiple SSOs in pdf
        pdf = request_api(
            endpoint,
            json={
                "n_or_d": row["r:packed_primary_provisional_designation"],
                "columns": columns,
            },
        )

        titles = [
            link.format(config_args["SITEURL"], i, i)
            for i in pdf["r:packed_primary_provisional_designation"].to_numpy()
        ]
        classes = ["SSO"] * len(pdf)
    else:
        label = "diaObjectId"
        titles = [
            link.format(
                config_args["SITEURL"],
                i.split("]")[0].split("[")[1],
                i.split("]")[0].split("[")[1],
            )
            for i in pdf["r:diaObjectId"].to_numpy()
        ]
        pdf["f:xm_simbad_otype"] = pdf["f:xm_simbad_otype"].replace("*", "Star")
        classes = pdf["f:xm_simbad_otype"].to_numpy()

    # Coordinate
    ras = pdf["r:ra"].to_numpy()
    decs = pdf["r:dec"].to_numpy()
    times = pdf["r:midpointMjdTai"].to_numpy()

    # Javascript. Note the use {{}} for dictionary
    # Force redraw of the Aladin lite window
    img = """var container = document.getElementById('aladin-lite-div-skymap');var txt = ''; container.innerHTML = txt;"""

    # Aladin lite
    img += f"""
    var a = A.aladin('#aladin-lite-div-skymap',
    {{
        target: '{ras[0]} {decs[0]}',
        survey: 'https://alasky.cds.unistra.fr/DESI-legacy-surveys/DR10/CDS_P_DESI-Legacy-Surveys_DR10_color/',
        showReticle: true,
        allowFullZoomout: true,
        showContextMenu: true,
        showCooGridControl: true,
        fov: 360,
        }}
    );
    """

    cats = []
    for ra, dec, time_, title, class_ in zip(ras, decs, times, titles, classes):
        if class_ in simbad_types:
            cat = f"cat_{simbad_types.index(class_)}"
            color = class_colors["Simbad"]
        elif class_ in class_colors.keys():
            cat = "cat_{}".format(class_.replace(" ", "_"))
            color = class_colors[class_]
        else:
            # Sometimes SIMBAD mess up names :-)
            cat = f"cat_{class_}"
            color = class_colors["Simbad"]

        if cat not in cats:
            img += f"""var {cat} = A.catalog({{name: '{class_}', sourceSize: 15, shape: 'circle', color: '{color}', onClick: 'showPopup', limit: 1000}});"""
            cats.append(cat)

        img += f"""{cat}.addSources([A.source({ra}, {dec}, {{'{label}': '{title}', 'Last alert': '{time_}', 'Fink label': '{class_}'}})]);"""

    for cat in sorted(cats):
        img += f"""a.addCatalog({cat});"""

    # img cannot be executed directly because of formatting
    # We split line-by-line and remove comments
    img_to_show = [i for i in img.split("\n") if "// " not in i]

    return " ".join(img_to_show)


def modal_skymap():
    """Modal containing the Sky Map

    Notes
    -----
    It uses visdcc to execute javascript from Aladin Lite

    Returns
    -------
    out: Modal
    """
    import visdcc

    button = dmc.Button(
        "Sky Map",
        id="open_modal_skymap",
        n_clicks=0,
        leftSection=DashIconify(icon="bi:stars"),
        color="gray",
        fullWidth=True,
        variant="default",
        radius="xl",
    )

    modal = html.Div([
        button,
        dbc.Modal(
            [
                # loading(
                dbc.ModalBody(
                    html.Div(
                        [
                            visdcc.Run_js(
                                id="aladin-lite-div-skymap",
                                style={
                                    "border": "0",
                                    "width": "100%",
                                    "height": "100%",
                                },
                            ),
                        ],
                        style={
                            "width": "100%",
                            "height": "100%",
                        },
                    ),
                    className="p-1",
                    style={"height": "30pc"},
                ),
                dbc.ModalFooter(
                    dmc.Button(
                        "Close",
                        id="close_modal_skymap",
                        className="ml-auto",
                        color="gray",
                        variant="default",
                        radius="xl",
                    ),
                ),
            ],
            id="modal_skymap",
            is_open=False,
            size="lg",
        ),
    ])

    return modal


clientside_callback(
    """
    function toggle_modal_skymap(n1, n2, is_open) {
        if (n1 || n2)
            return ~is_open;
        else
            return is_open;
    }
    """,
    Output("modal_skymap", "is_open"),
    [Input("open_modal_skymap", "n_clicks"), Input("close_modal_skymap", "n_clicks")],
    [State("modal_skymap", "is_open")],
    prevent_initial_call=True,
)


def populate_result_table(data, columns):
    """Define options of the results table, and add data and columns"""
    page_size = 100
    markdown_options = {"link_target": "_blank"}

    table = dash_table.DataTable(
        data=data,
        columns=columns,
        id="result_table",
        page_size=page_size,
        # page_action='none',
        style_as_list_view=True,
        sort_action="native",
        filter_action="native",
        markdown_options=markdown_options,
        # fixed_columns={'headers': True, 'data': 1},
        style_data={
            "backgroundColor": "rgb(248, 248, 248, 1.0)",
        },
        style_table={"maxWidth": "100%", "overflowX": "scroll"},
        style_cell={
            "padding": "5px",
            "textAlign": "right",
            "overflow": "hidden",
            "font-family": "sans-serif",
            "fontSize": 14,
        },
        style_data_conditional=[
            {
                "if": {"column_id": "r:diaObjectId"},
                "backgroundColor": "rgb(240, 240, 240, 1.0)",
            }
        ],
        style_header={
            "backgroundColor": "rgb(230, 230, 230)",
            "fontWeight": "bold",
            "textAlign": "center",
        },
        # Align the text in Markdown cells
        css=[dict(selector="p", rule="margin: 0; text-align: left")],
    )
    return table


@app.callback(
    [
        Output("result_table", "data"),
        Output("result_table", "columns"),
    ],
    [
        Input("field-dropdown2", "value"),
    ],
    [
        State("result_table", "data"),
        State("result_table", "columns"),
    ],
)
def update_table(field_dropdown, data, columns):
    """Update table by adding new columns (no server call)"""
    changed_id = [p["prop_id"] for p in dash.callback_context.triggered][0]
    # Adding new columns (no client call)
    if "field-dropdown2" in changed_id:
        if field_dropdown is None or len(columns) == 0:
            raise PreventUpdate

        incolumns = any(c.get("id") == field_dropdown for c in columns)

        if incolumns is True:
            raise PreventUpdate

        columns.append({
            "name": field_dropdown,
            "id": field_dropdown,
            "type": "numeric",
            "format": dash_table.Format.Format(precision=8),
            "presentation": "markdown"
            if field_dropdown == "r:diaObjectId"
            else "input",
            # 'hideable': True,
        })

        return data, columns
    else:
        raise PreventUpdate


# Prepare and display the results
@app.callback(
    [
        Output("results", "children"),
        Output("logo", "is_open"),
        Output("search_bar_submit", "children", allow_duplicate=True),
        Output("search_history_store", "data"),
    ],
    [
        Input("search_bar_input", "n_submit"),
        Input("search_bar_submit", "n_clicks"),
        # Next input uses dynamically created source, so has to be pattern-matching
        Input({"type": "search_bar_suggestion", "value": ALL}, "n_clicks"),
        Input("url", "search"),
        Input("alert-object-switch-card", "checked"),
        Input("results_table_switch", "checked"),
    ],
    State("search_bar_input", "value"),
    State("search_history_store", "data"),
    # prevent_initial_call=True
    prevent_initial_call="initial_duplicate",
    # FIXME: Hum, why this one is needed?
    # _allow_dynamic_callbacks=True,
    running=[(Output("search_bar_submit", "loading"), True, False)],
)
def results(
    n_submit,
    n_clicks,
    s_n_clicks,
    searchurl,
    unique_objects,
    show_table,
    value,
    history,
):
    """Parse the search string and query the database"""
    ctx = dash.callback_context
    triggered_id = ctx.triggered[0]["prop_id"].split(".")[0]
    if not triggered_id:
        # FIXME: ???
        triggered_id = "url"

    # Safeguards against triggering on initial mount of components
    if (
        (triggered_id == "search_bar_input" and not n_submit)
        or (triggered_id == "search_bar_submit" and not n_clicks)
        or (
            triggered_id == '{"type":"search_bar_suggestion","value":0}'
            and (not s_n_clicks or not s_n_clicks[0])
        )
        or (triggered_id == "url" and not searchurl)
    ):
        raise PreventUpdate

    if not value and not searchurl:
        # TODO: show back the logo?..
        return None, no_update, no_update, no_update

    colnames_to_display = {
        "r:diaObjectId": "diaObjectId",
        "r:ra": "RA (deg)",
        "r:dec": "Dec (deg)",
        # "r:nDiaSources": "Number of measurements",
    }

    if searchurl and triggered_id == "url":
        # Parse GET parameters from url
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(searchurl).query))
        # Construct the query from them
        query = {}
        for _ in ["action", "partial", "object"]:
            if _ in params:
                query[_] = params.pop(_)
        query["params"] = params
    else:
        value = value.strip()
        query = parse_query(value)

    if not query or not query["action"]:
        return None, no_update, no_update, no_update

    if query["action"] != "tag" and "trend" in query["params"]:
        msg = "trend is experimental and can only be used with tag search. Add the keyword `tag=` to your search."
        return (
            dbc.Alert(msg, color="warning", className="shadow-sm"),
            no_update,
            no_update,
            history,
        )

    if "last" in query["params"] and query["action"] == "unknown":
        msg = (
            "last must be used with tag search. Add the keyword `tag=` to your search."
        )
        return (
            dbc.Alert(msg, color="warning", className="shadow-sm"),
            no_update,
            no_update,
            history,
        )

    if query["action"] == "unknown":
        return (
            dbc.Alert(
                f"Query not recognized: {value}",
                color="danger",
                className="shadow-sm",
            ),
            no_update,
            no_update,
            no_update,
        )

    elif query["action"] == "diaObjectid":
        # Search objects by diaObjectId
        msg = "ObjectId search with {} name {}".format(
            "partial" if query.get("partial") else "exact", query["object"]
        )
        endpoint = "/api/v1/sources"
        # FIXME: we query entire LC to finally get the idmax...
        pdf = request_api(
            endpoint,
            json={
                "diaObjectId": str(query["object"]),
            },
        )
        if not pdf.empty:
            pdf = pdf.loc[pdf.groupby("r:diaObjectId")["r:midpointMjdTai"].idxmax()]
        main_id = "r:diaObjectId"

    elif query["action"] == "sso":
        # Solar System Objects
        msg = "Solar System object search with name {}".format(query["params"]["sso"])
        endpoint = "/api/v1/sso"
        pdf = request_api(endpoint, json={"n_or_d": query["params"]["sso"]})
        if not pdf.empty:
            pdf = pdf.loc[pdf.groupby("r:ssObjectId")["r:midpointMjdTai"].idxmax()]
        main_id = "r:packed_primary_provisional_designation"
        colnames_to_display.pop("r:diaObjectId")
        colnames_to_display.pop("r:ra")
        colnames_to_display.pop("r:dec")
        colnames_to_display.update({main_id: "Packed name"})
        colnames_to_display.update({"f:sso_name": "Designation"})
        colnames_to_display.update({"r:extendedness": "Extendedness"})

    elif query["action"] == "tracklet":
        # Tracklet by (partial) name
        msg = "Tracklet search with {} name {}".format(
            "partial" if query.get("partial") else "exact", query["object"]
        )
        payload = {"id": query["object"]}

        endpoint = "/api/v1/tracklet"
        pdf = request_api(endpoint, json=payload)
        main_id = "r:diaObjectId"

    elif query["action"] == "conesearch":
        # Conesearch
        ra = float(query["params"].get("ra"))
        dec = float(query["params"].get("dec"))
        # Default is 10 arcsec, max is 5 degrees
        sr = min(float(query["params"].get("r", 10)), 18000)

        msg = (
            f"Cone search with center at {ra:.4f} {dec:.3f} and radius {sr:.1f} arcsec"
        )

        payload = {
            "ra": ra,
            "dec": dec,
            "radius": sr,
        }

        if "after" in query["params"]:
            startdate = isoify_time(query["params"]["after"])

            msg += f" after {startdate}"

            payload["startdate"] = startdate

        if "before" in query["params"]:
            stopdate = isoify_time(query["params"]["before"])

            msg += f" before {stopdate}"

            payload["stopdate"] = stopdate

        elif "window" in query["params"]:
            window = query["params"]["window"]

            msg += f" window {window} days"

            payload["window"] = window

        endpoint = "/api/v1/conesearch"
        pdf = request_api(endpoint, json=payload)
        main_id = "r:diaObjectId"

        colnames_to_display = {
            "r:diaObjectId": "diaObjectId",
            "v:separation_degree": "Separation (degree)",
            "f:finkclass": "Classification",
            "r:nDiaSources": "Number of measurements",
            # "v:lapse": "Time variation (day)",
        }

    elif query["action"] == "tag":
        # Class-based search
        alert_tag = query["params"].get("tag")

        n_last = int(query["params"].get("last", 100))

        msg = f"Last {n_last} objects with tag '{alert_tag}'"

        payload = {"tag": alert_tag, "n": n_last}

        if "after" in query["params"]:
            startdate = isoify_time(query["params"]["after"])

            msg += f" after {startdate}"

            payload["startdate"] = startdate

        if "before" in query["params"]:
            stopdate = isoify_time(query["params"]["before"])

            msg += f" before {stopdate}"

            payload["stopdate"] = stopdate

        endpoint = "/api/v1/tags"
        pdf = request_api(endpoint, json=payload)
        main_id = "r:diaObjectId"

        # If the returned payload is not empty, insert
        # the number of measurements
        if not pdf.empty:
            unique_oids = [str(i) for i in pdf[main_id].unique()]
            vals = request_api(
                "/api/v1/objects",
                json={
                    "diaObjectId": ",".join(unique_oids),
                    "columns": "r:nDiaSources,r:diaObjectId,r:lastDiaSourceMjdTai",
                },
                output="json",
            )
            nsources = {v["r:diaObjectId"]: v["r:nDiaSources"] for v in vals}
            pdf["r:nDiaSources"] = pdf[main_id].apply(lambda x: nsources.get(x, -1))
            colnames_to_display.update({"r:nDiaSources": "Number of measurements"})

            pdf["r:lastseen"] = pdf["r:midpointMjdTai"].apply(
                lambda x: Time(x, format="mjd", scale="tai").utc.iso
            )
            colnames_to_display.update({"r:lastseen": "Last seen (UTC)"})

    elif query["action"] == "explore":
        # Class-based search
        alert_class = query["params"].get("explore")
        msg = f"Last 10 alerts from '{alert_class}'"
        payload = {"class": alert_class}
        endpoint = "/api/v1/explore"

        pdf = request_api(endpoint, json=payload)

        # If the returned payload is not empty, insert
        # the number of measurements
        if alert_class.startswith("SSO"):
            main_id = "r:packed_primary_provisional_designation"
            # This is required for table view (where to take the schema from)
            endpoint = "/api/v1/sso"
            colnames_to_display.pop("r:diaObjectId")
            colnames_to_display.pop("r:ra")
            colnames_to_display.pop("r:dec")
            colnames_to_display.update({main_id: "Packed name"})
            # colnames_to_display.update({"f:sso_name": 'Designation'})
            colnames_to_display.update({"r:extendedness": "Extendedness"})
        else:
            main_id = "r:diaObjectId"

        # For static sources, insert the number of sources
        if not pdf.empty and not alert_class.startswith("SSO"):
            unique_oids = [str(i) for i in pdf[main_id]]
            endpoint = "/api/v1/objects"
            json_payload = {
                "diaObjectId": ",".join(unique_oids),
                "columns": "r:nDiaSources,r:diaObjectId,r:lastDiaSourceMjdTai",
            }
            unique_oids = [str(i) for i in pdf[main_id]]
            vals = request_api(
                endpoint,
                json=json_payload,
                output="json",
            )

            nsources = {v["r:diaObjectId"]: v["r:nDiaSources"] for v in vals}
            pdf["r:nDiaSources"] = pdf[main_id].apply(lambda x: nsources.get(x, -1))
            colnames_to_display.update({"r:nDiaSources": "Number of measurements"})

            pdf["r:lastseen"] = pdf["r:midpointMjdTai"].apply(
                lambda x: Time(x, format="mjd", scale="tai").utc.iso
            )
            colnames_to_display.update({"r:lastseen": "Last seen (UTC)"})

    elif query["action"] == "anomaly":
        # Anomaly search
        n_last = int(query["params"].get("last", 100))

        msg = f"Last {n_last} anomalies"

        payload = {"n": n_last}

        if "after" in query["params"]:
            startdate = isoify_time(query["params"]["after"])

            msg += f" after {startdate}"

            payload["start_date"] = startdate

        if "before" in query["params"]:
            stopdate = isoify_time(query["params"]["before"])

            msg += f" before {stopdate}"

            payload["stop_date"] = stopdate

        endpoint = "/api/v1/anomaly"
        pdf = request_api("/api/v1/anomaly", json=payload)
        main_id = "r:diaObjectId"

    else:
        return (
            dbc.Alert(
                f"Unhandled query: {query}",
                color="danger",
                className="shadow-sm",
            ),
            no_update,
            no_update,
            no_update,
        )

    # Add magnitudes to the table view
    if "r:psfFlux" in pdf.columns:
        pdf["r:magdiff"], _ = flux_to_mag(pdf["r:psfFlux"], pdf["r:psfFluxErr"])
        colnames_to_display.update({"r:magdiff": "Magnitude (diff)"})
        pdf["r:magsci"], _ = flux_to_mag(pdf["r:scienceFlux"], pdf["r:scienceFluxErr"])
        colnames_to_display.update({"r:magsci": "Magnitude (sci)"})

    # Add to history
    if not history:
        history = []
    while value in history:
        history.remove(value)  # Remove duplicates
    history.append(value)
    history = history[-10:]  # Limit it to 10 latest entries

    units = "alerts"
    if not pdf.empty and unique_objects and ("r:diaObjectId" in pdf.columns):
        # Keep only 1 alert per object. Only work for static objects
        pdf = pdf.drop_duplicates(["r:diaObjectId"], ignore_index=True, keep="first")
        units = "unique objects"

    if query["action"] == "conesearch":
        # For conesearch, we store only the last alert of
        # each object -- which means effectively unique objects
        units = "unique objects"

    msg = "{} - {} found".format(
        msg, "nothing" if pdf.empty else str(len(pdf.index)) + " {}".format(units)
    )

    if pdf.empty:
        # text, header = text_noresults(query, query_type, dropdown_option, searchurl)
        return (
            dbc.Alert(msg, color="warning", className="shadow-sm"),
            no_update,
            no_update,
            history,
        )
    else:
        # Make clickable objectId
        pdf[main_id] = pdf[main_id].apply(markdownify_objectid)

        # Sort the results
        if query["action"] == "conesearch":
            # FIXME: replace by first/last
            # pdf["v:lapse"] = pdf["r:midpointMjdTai"] - pdf["r:validityStartMjdTai"]
            data = pdf.sort_values("v:separation_degree", ascending=True)
        else:
            data = pdf.sort_values("r:midpointMjdTai", ascending=False)

        if show_table:
            data = data.to_dict("records")

            columns = [
                {
                    "id": c,
                    "name": colnames_to_display[c],
                    "type": "numeric",
                    "format": dash_table.Format.Format(precision=8),
                    # 'hideable': True,
                    "presentation": "markdown" if c == main_id else "input",
                }
                for c in colnames_to_display.keys()
            ]

            table = populate_result_table(data, columns)
            results_ = display_table_results(table, endpoint)
        else:
            results_ = display_cards_results(pdf)

        results = [
            # Common header for the results
            dbc.Row(
                [
                    dbc.Col(msg, md="auto"),
                    dbc.Col(
                        dbc.Row(
                            [
                                dbc.Col(modal_skymap(), xs="auto"),
                                dbc.Col(
                                    help_popover(
                                        dcc.Markdown(msg_info),
                                        id="help_msg_info",
                                        trigger=dmc.ActionIcon(
                                            DashIconify(icon="mdi:help"),
                                            id="help_msg_info",
                                            color="gray",
                                            variant="default",
                                            radius="xl",
                                            size="lg",
                                        ),
                                    ),
                                    xs="auto",
                                ),
                            ],
                            justify="end",
                        ),
                        md="auto",
                    ),
                ],
                align="end",
                justify="between",
                className="m-2",
            ),
        ] + results_

        return results, False, no_update, history


@app.callback(
    Output("results_paginated", "children"),
    Input("results_pagination", "value"),
    State("results_store", "data"),
    State("results_page_size_store", "data"),
)
def on_paginate(page, data, page_size):
    pdf = pd.read_json(io.StringIO(data))
    page_size = int(page_size)

    if not page:
        page = 1

    results = []

    # Slice to selected page
    pdf_ = pdf.iloc[(page - 1) * page_size : min(page * page_size, len(pdf.index))]

    for i, row in pdf_.iterrows():
        card = card_search_result(row, i)
        if card is not None:
            # prevent objects with no ID (tag bug)
            results.append(card)

    return results


# Scroll to top on paginate
clientside_callback(
    """
    function scroll_top(value) {
        document.querySelector('#search_bar').scrollIntoView({behavior: "smooth"})
        return dash_clientside.no_update;
    }
    """,
    Output("results_pagination", "page"),  # Fake output!!!
    Input("results_pagination", "page"),
    prevent_initial_call=True,
)


@app.callback(
    [
        Output(
            {
                "type": "search_results_lightcurve",
                "main_id": MATCH,
                "is_sso": MATCH,
                "index": MATCH,
            },
            "children",
        ),
        Output(
            {"type": "indicator", "main_id": MATCH, "is_sso": MATCH, "index": MATCH},
            "children",
        ),
        Output(
            {"type": "flags", "main_id": MATCH, "is_sso": MATCH, "index": MATCH},
            "children",
        ),
        Output(
            {
                "type": "popover_indicator",
                "main_id": MATCH,
                "is_sso": MATCH,
                "index": MATCH,
            },
            "children",
        ),
    ],
    [
        Input(
            {
                "type": "search_results_lightcurve",
                "main_id": MATCH,
                "is_sso": MATCH,
                "index": MATCH,
            },
            "id",
        ),
        Input("color_scale", "value"),
        Input("select-units", "value"),
        Input("select-measurement", "value"),
        Input("select-lc-control", "value"),
    ],
)
def on_load_lightcurve(lc_id, color_scale, units, measurement, plot_control):
    """Draw lightcurve on cards"""
    layout = dict(
        margin=dict(l=50, r=0, b=0, t=0),
        hovermode="closest",
        plot_bgcolor="white",
        paper_bgcolor="white",
        showlegend=True,
        shapes=[],
        hoverlabel={
            "align": "left",
        },
        legend=dict(
            font=dict(size=10),
            orientation="h",
            # xanchor="right",
            x=0,
            y=1.2,
            bgcolor="rgba(218, 223, 225, 0.5)",
        ),
        xaxis={
            "title": "Observation date",
            "automargin": True,
        },
        yaxis={
            "automargin": True,
        },
    )
    if lc_id:
        fig, indicator, flags, popover_text = draw_lightcurve_preview(
            main_id=lc_id["main_id"],
            is_sso=lc_id["is_sso"],
            color_scale=color_scale,
            units=units,
            measurement=measurement,
            layout=layout,
            switch_layout="plain",
        )
        CONFIG_PLOT["toImageButtonOptions"]["filename"] = str(lc_id["main_id"])

        # in-place replacement
        if plot_control == "full":
            CONFIG_PLOT["modeBarButtonsToRemove"] = []
        else:
            CONFIG_PLOT["modeBarButtonsToRemove"] = [
                "zoom2d",
                "zoomIn2d",
                "zoomOut2d",
                "toggleSpikelines",
                "pan2d",
                "select2d",
                "lasso2d",
                "autoScale2d",
                "hoverClosestCartesian",
                "hoverCompareCartesian",
            ]
        return (
            dcc.Graph(
                figure=fig,
                config=CONFIG_PLOT,
                style={"width": "100%", "height": "15pc"},
                responsive=True,
            ),
            indicator,
            flags,
            html.Div(popover_text),
        )

    return no_update, no_update


@app.callback(
    [
        Output(
            {"type": "search_results_cutouts", "diaSourceId": MATCH, "index": MATCH},
            "children",
        ),
        Output(
            {"type": "cutout-size", "diaSourceId": MATCH, "index": MATCH},
            "children",
        ),
    ],
    [
        Input(
            {"type": "search_results_cutouts", "diaSourceId": MATCH, "index": MATCH},
            "id",
        ),
    ],
)
def on_load_cutouts(lc_id):
    """Display Science cutouts on cards"""
    if lc_id:
        fig, size = draw_cutouts_quickview(lc_id["diaSourceId"])
        return html.Div(
            fig,
            style={"width": "12pc", "height": "12pc"},
        ), size

    return no_update, no_update
