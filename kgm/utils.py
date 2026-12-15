import datetime
import re
from collections.abc import Generator
from enum import Enum
from pathlib import Path

import httpx2
from rdflib import BNode, Graph, Literal, Node, URIRef
from rdflib.namespace import DCAT, OWL, PROF, RDF, SDO, SKOS, XSD

import kgm
from kgm.definednamespaces import MRR, PREZ
from kgm.rdf import load_graph
from kgm.sparql import query

KNOWN_PROFILES = {
    URIRef("http://www.opengis.net/def/geosparql"): {
        "path": Path(__file__).parent / "validators/geosparql-1.1.ttl",
        "main_entity_classes": [SDO.Dataset, DCAT.Dataset],
    },
    URIRef("https://data.idnau.org/pid/cp"): {
        "path": Path(__file__).parent / "validators/idn-cp.ttl",
        "main_entity_classes": [SDO.Dataset, DCAT.Dataset],
    },
    URIRef("https://linked.data.gov.au/def/vocpub/validator"): {
        "path": Path(__file__).parent / "validators/vocpub-5.2.ttl",
        "main_entity_classes": [SKOS.ConceptScheme],
    },
    URIRef("https://linked.data.gov.au/def/vocpub/validator"): {
        "path": Path(__file__).parent / "validators/vocpub-5.2.ttl",
        "main_entity_classes": [SKOS.ConceptScheme],
    },
    URIRef("https://linked.data.gov.au/def/loci-dp"): {
        "path": Path(__file__).parent / "validators/locidp.ttl",
        "main_entity_classes": [SDO.Dataset, DCAT.Dataset],
    },
    URIRef("https://linked.data.gov.au/def/bcp"): {
        "path": Path(__file__).parent / "validators/bcp.ttl",
        "main_entity_classes": [SDO.Dataset, DCAT.Dataset],
    },
}

KNOWN_ENTITY_CLASSES = [
    SKOS.ConceptScheme,
    OWL.Ontology,
    DCAT.Catalog,
    DCAT.Dataset,
    DCAT.Resource,
    SDO.CreativeWork,
    SDO.DataCatalog,
    SDO.Dataset,
    SDO.DefinedTerm,
    URIRef("http://www.w3.org/ns/shacl#ShapesGraph"),
]

SYSTEM_GRAPH_IRI = URIRef("https://olis.dev/system")


def path_or_url(s: str) -> Path | str:
    """Converts a string into a Path, preserving http(s)://..."""
    if s.startswith("http") and "://" in str(s):
        return s
    else:
        return Path(s)


def localise_path(p: Path | str, root: Path) -> Path:
    if str(p).startswith("http") and "://" in str(p):
        return p
    else:
        return Path(str(p).replace(str(root) + "/", ""))


def absolutise_path(p: Path | str, root: Path) -> Path | str:
    if str(p).startswith("http") and "://" in str(p):
        if "://" not in str(p):
            return str(p).replace(":/", "://")
        else:
            return str(p)
    else:
        return root / p


def get_files_from_artifact(
    manifest: Path | tuple[Path, Path, Graph], artifact: Node
) -> list[Path | str] | Generator[Path]:
    """Returns an iterable (list or generator) of Path objects for files within an artifact literal.

    This function will correctly interpret artifacts such as 'file.ttl', '*.ttl', '**/*.trig' etc.
    """
    manifest_path, manifest_root, manifest_graph = get_manifest_paths_and_graph(
        manifest
    )

    if str(artifact).startswith("http") and "://" in str(artifact):
        return [str(artifact)]
    elif isinstance(artifact, Literal):
        if not any(marker in str(artifact) for marker in "*?["):
            return [manifest_root / path_or_url(str(artifact))]
        else:
            pattern = Path(str(artifact))
            root = Path(pattern.anchor) if pattern.is_absolute() else manifest_root
            if pattern.is_absolute():
                pattern = pattern.relative_to(root)
            return (file for file in root.glob(str(pattern)) if file.is_file())
    elif isinstance(artifact, BNode):
        contentLocation = manifest_graph.value(
            subject=artifact, predicate=SDO.contentLocation
        )
        return get_files_from_artifact(
            (manifest_path, manifest_root, manifest_graph), contentLocation
        )
    else:
        raise TypeError(f"Unsupported artifact type: {type(artifact)}")


def get_identifier_from_file(file: Path) -> list[URIRef]:
    """Returns a list if RDFLib graph identifier (URIRefs) from a triples or quads file
    for all KNOWN_ENTITY_CLASSES objects"""
    if file.name.endswith(".ttl"):
        g = load_graph(file)
        for entity_class in KNOWN_ENTITY_CLASSES:
            v = g.value(predicate=RDF.type, object=entity_class)
            if v is not None:
                return [v]
    elif file.name.endswith(".trig"):
        gs = []
        d = load_graph(file)
        for g in d.graphs():
            gs.append(g.identifier)
        return gs
    else:
        return []


def get_manifest_paths_and_graph(
    manifest: Path | tuple[Path, Path, Graph],
) -> (Path, Graph):
    """Reads either a Manifest file from a Path, or a Manifest file from a Path and its root directory,
    a Path, and the Manifest as a deserialized Graph and returns the Manifest Path, its root dir as a Path
    and its content as a Graph"""

    if isinstance(manifest, Path):
        manifest_path = manifest
        manifest_root = Path(manifest).parent.resolve()
        manifest_graph = kgm.validate(manifest)
    else:  # (Path, Path, Graph)
        manifest_path = manifest[0]
        manifest_root = manifest[1]
        manifest_graph = manifest[2]

    return manifest_path, manifest_root, manifest_graph


def resource_is_ignored(manifest_graph: Graph, resource: Node) -> bool:
    """Whether a resource descriptor opts all of its artifacts out of processing."""
    return (resource, PREZ.ignore, Literal(True)) in manifest_graph


def get_catalogue_iri_from_manifest(
    manifest: Path | tuple[Path, Path, Graph],
) -> URIRef:
    manifest_path, manifest_root, manifest_graph = get_manifest_paths_and_graph(
        manifest
    )

    for m in manifest_graph.subjects(RDF.type, PREZ.Manifest):
        for r in manifest_graph.objects(m, PROF.hasResource):
            if resource_is_ignored(manifest_graph, r):
                continue
            for role in manifest_graph.objects(r, PROF.hasRole):
                if role == MRR.CatalogueData:
                    artifacts = manifest_graph.objects(r, PROF.hasArtifact)
                    for x in artifacts:
                        a = x
                    if isinstance(a, Literal):
                        a_graph = load_graph(manifest_root / str(a))
                        return a_graph.value(
                            predicate=RDF.type, object=DCAT.Catalog
                        ) or a_graph.value(predicate=RDF.type, object=SDO.DataCatalog)

    raise ValueError(f"No catalogue object IRI found in Manifest {manifest_root}")


def target_contains_this_manifests_catalogue(
    manifest: Path | tuple[Path, Path, Graph],
    sparql_endpoint: str = None,
    http_client: httpx2.Client | None = None,
) -> bool:
    # get the IRI of the catalogue from the manifest
    cat_iri = get_catalogue_iri_from_manifest(manifest)

    q = """
        PREFIX olis: <https://olis.dev/>
        
        ASK
        WHERE {
          GRAPH olis:system {
            VALUES ?graph_type {
              olis:RealGraph 
              olis:VirtualGraph
            }
            <xxx> a ?graph_type
          }
        }
        """.replace("xxx", cat_iri)

    print(q)

    return query(
        sparql_endpoint,
        q,
        http_client=http_client,
        return_format="python",
        return_bindings_only=True,
    )


def make_httpx2_client(
    sparql_username: str = None,
    sparql_password: str = None,
    timeout: int = 120,
    *,
    transport: httpx2.BaseTransport | None = None,
) -> httpx2.Client:
    auth = None
    if sparql_username:
        if sparql_password:
            auth = httpx2.BasicAuth(sparql_username, sparql_password)
    return httpx2.Client(auth=auth, timeout=timeout, transport=transport)


def get_artifact_main_entity_iri(
    artifact: Path,
    manifest: Path | tuple[Path, Path, Graph],
    artifact_graph: Graph = None,
    cc: URIRef = None,
    atype: URIRef | list[URIRef] | None = None,
) -> URIRef:
    """Gets the IRI of the instance of the Main Entity in an artifact where the class of the Main Entity is either
    one of KNOWN_ENTITY_CLASSES or supplied in the Manifest either as a class to search for - by using schema:additionalType
     - or by directly indicating the IRI of the main Entity with schema:mainEntity"""

    # load the manifest
    # get Main Entity directly from Manifest mainEntity indicated
    # load the artifact graph
    # check artifact graph load
    # get Main Entity class using specified atype
    # get Main Entity class via Manifest additionalType indicated
    # get Main Entity class via known profiles' classes
    # get Main Entity classes from KNOWN_ENTITY_CLASSES static list
    # build the query to look for the Main Entity in the artifact
    # check artifact query return
    # query the artifact for the Main Entity
    # check the Main Entity query return
    # return

    known_entity_classes = []

    # load the manifest
    manifest_path, manifest_root, manifest_graph = get_manifest_paths_and_graph(
        manifest
    )

    # get Main Entity directly from Manifest mainEntity indicated
    import os

    artifact_path_abs = absolutise_path(artifact, manifest_root)
    artifact_path_rel = os.path.relpath(artifact, start=os.path.dirname(manifest_path))
    artifact_file = artifact.name
    # artifact_path_rel = Path(str(artifact_path_abs).replace(os.path.commonpath([artifact.parent, manifest_root]), "")) / artifact_file
    q = (
        """
        PREFIX prof: <http://www.w3.org/ns/dx/prof/>
        PREFIX schema: <https://schema.org/>
    
        SELECT ?iri
        WHERE {
            VALUES ?cl {
                "{artifact_path_abs}"
                "{artifact_path_rel}"
                "{artifact_file}"
            }
            ?resource prof:hasArtifact ?bn .
            ?bn schema:contentLocation ?cl .            
            ?bn schema:mainEntity ?iri .
        }
        """.replace("{artifact_path_abs}", str(artifact_path_abs))
        .replace("{artifact_path_rel}", str(artifact_path_rel))
        .replace("{artifact_file}", str(artifact_file))
    )

    for r in manifest_graph.query(q):
        return URIRef(r["iri"])

    # load the artifact graph
    g = artifact_graph if artifact_graph is not None else load_graph(artifact_path_abs)

    # check artifact graph load
    if not isinstance(g, Graph):
        raise ValueError(
            f"Could not load a graph of the artifact at {artifact_path_abs}"
        )

    # get Main Entity class using specified atype
    if isinstance(atype, list):
        known_entity_classes.extend(str(cls) for cls in atype)
    elif atype is not None:
        known_entity_classes.append(str(atype))

    # get Main Entity class via Manifest additionalType indicated
    if len(known_entity_classes) < 1:
        q = (
            """
            PREFIX prof: <http://www.w3.org/ns/dx/prof/>
            PREFIX schema: <https://schema.org/>
            
            SELECT DISTINCT ?at
            WHERE {
                VALUES ?art {
                    "{artifact_path_abs}"
                    "{artifact_path_rel}"
                    "{artifact_file}"
                }
                ?resource 
                    prof:hasArtifact ?art ;        
                    schema:additionalType ?at ;
                .
            }
            """.replace("{artifact_path_abs}", str(artifact_path_abs))
            .replace("{artifact_path_rel}", str(artifact_path_rel))
            .replace("{artifact_file}", str(artifact_file))
        )

        for r in manifest_graph.query(q):
            known_entity_classes.append(r["at"])

    # get Main Entity class via known profiles' classes
    if len(known_entity_classes) < 1:
        if cc is not None:
            if cc in KNOWN_PROFILES.keys():
                for m_e_c in KNOWN_PROFILES[cc]["main_entity_classes"]:
                    known_entity_classes.append(str(m_e_c))

    # get Main Entity classes from KNOWN_ENTITY_CLASSES static list
    known_entity_classes = list(
        dict.fromkeys(str(x) for x in [*known_entity_classes, *KNOWN_ENTITY_CLASSES])
    )

    # build the query to look for the Main Entity in the artifact
    known_entity_classes_str = f"<{'>\n                <'.join(known_entity_classes)}>"
    q = f"""
        SELECT DISTINCT ?me
        WHERE {{
            VALUES ?t {{
                {known_entity_classes_str.strip()}
            }}
            ?me a ?t .
        }}
        """
    mes = []

    # query the artifact for the Main Entity
    for r in query(g, q, return_format="python", return_bindings_only=True):
        if r.get("me"):
            mes.append(r["me"])

    # check the Main Entity query return
    if len(mes) != 1:
        if len(mes) > 1:
            raise ValueError(
                f"The artifact at {artifact_path_abs} has more than one Main Entity: {', '.join(mes)} "
                f"based on the class {cc if cc is not None else '(none given)'}. There must only be one."
            )
        else:
            raise ValueError(
                f"The artifact at {artifact_path_abs} has no recognizable Main Entity, "
                f"based on the classes {cc if cc is not None else '(none given)'}. There must be one."
            )

    # return
    return URIRef(mes[0])


def get_version_indicators_local(
    manifest: Path | tuple[Path, Path, Graph], artifact: Path, version_indicators: dict
):
    manifest_path, manifest_root, manifest_graph = get_manifest_paths_and_graph(
        manifest
    )
    artifact_path = absolutise_path(artifact, manifest_root)
    artifact_graph = load_graph(artifact_path)

    # if we aren't given a Main Entity, let's look for one using the Main Entity Classes
    if version_indicators.get("main_entity") is None:
        version_indicators["main_entity"] = get_artifact_main_entity_iri(
            artifact,
            (manifest_path, manifest_root, manifest_graph),
            artifact_graph,
            version_indicators.get("conformance_claim"),
            version_indicators.get("additional_types")
            or version_indicators.get("additional_type"),
        )

    # if we have a Main Entity at this point, we can get the content-based Indicators
    if version_indicators.get("main_entity") is not None:
        q = f"""
            PREFIX dcterms: <http://purl.org/dc/terms/>
            PREFIX owl: <http://www.w3.org/2002/07/owl#>
            PREFIX schema: <https://schema.org/>
            
            SELECT ?md ?vi ?v
            WHERE {{
                OPTIONAL {{
                    <{version_indicators["main_entity"]}> dcterms:modified|schema:dateModified ?md .
                }}
                
                OPTIONAL {{
                    <{version_indicators["main_entity"]}> owl:versionIRI ?vi .
                }}
                
                OPTIONAL {{
                 <{version_indicators["main_entity"]}> owl:versionInfo|schema:version ?v .
             }}
            }}
            """
        # only use values for Version Indicators if not already present - i.e. from the manifest
        for r in query(
            artifact_graph, q, return_format="python", return_bindings_only=True
        ):
            if version_indicators.get("modified_date") is None:
                if r.get("md") is not None:
                    version_indicators["modified_date"] = r["md"]
            if version_indicators.get("version_iri") is None:
                if r.get("vi") is not None:
                    version_indicators["version_iri"] = r["vi"]
            if version_indicators.get("version_info") is None:
                if r.get("v") is not None:
                    version_indicators["version_info"] = r["v"]
    # if not, we may still get file-based indicators
    if artifact_path.is_file():
        version_indicators["file_size"] = artifact_path.stat().st_size

    return


def print_local_version_indicators(
    file: Path | str, manifest: Path | str | None = None
) -> None:
    """Print the version metadata sync() reads from a local RDF file.

    If the file is listed in the manifest, use its metadata before inspecting the RDF.
    File size is reported for context but is not used in version comparison.
    """
    path = Path(file).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Not a local file: {path}")

    indicators = {}
    manifest_data = (path, path.parent, Graph())
    if manifest is not None:
        manifest_path = Path(manifest).resolve()
        supplied_manifest = (
            manifest_path,
            manifest_path.parent,
            load_graph(manifest_path),
        )
        for artifact, metadata in _get_manifest_artifact_metadata(
            supplied_manifest
        ).items():
            if isinstance(artifact, Path) and artifact.resolve() == path:
                print("Given file found as an artifact in the manifest")
                indicators = metadata
                manifest_data = supplied_manifest
                break

    get_version_indicators_local(manifest_data, path, indicators)

    print(f"File: {file}")
    for key, label in (
        ("main_entity", "Main entity"),
        ("modified_date", "Modified date"),
        ("version_iri", "Version IRI"),
        ("version_info", "Version info"),
    ):
        value = indicators.get(key)
        print(f"{label}: {value if value is not None else '(not set)'}")
    print(f"File size (not compared): {indicators['file_size']} bytes")


def get_version_indicators_sparql(
    main_entity: str,
    sparql_endpoint: str,
    http_client: httpx2.Client | None = None,
) -> dict:
    if not sparql_endpoint.startswith("http") and "://" in str(sparql_endpoint):
        raise ValueError(
            f"The sparql_endpoint you have supplied does not look valid: {sparql_endpoint}"
        )

    indicators = {
        "modified_date": None,
        "version_info": None,
        "version_iri": None,
        "file_size": None,
        "main_entity": main_entity,
    }

    q = f"""
        PREFIX dcterms: <http://purl.org/dc/terms/>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        PREFIX schema: <https://schema.org/>

        SELECT ?md ?vi ?v
        WHERE {{
            GRAPH ?g {{
                VALUES ?me {{
                    <{main_entity}>
                    <{main_entity + "-catalogue"}>
                }}
                OPTIONAL {{
                    ?me dcterms:modified|schema:dateModified ?md .
                }}
    
                OPTIONAL {{
                    ?me owl:versionIRI ?vi .
                }}
    
                OPTIONAL {{
                    ?me owl:versionInfo|schema:version ?v .
                }}
            }}
        }}
        """
    res = query(
        sparql_endpoint,
        q,
        http_client=http_client,
        return_format="python",
        return_bindings_only=True,
    )
    if len(res) == 0:
        raise ValueError(
            "The system got no results from its querying of the SPARQL endpoint"
        )

    for r in res:
        if r.get("md") is not None:
            indicators["modified_date"] = r["md"]
        if r.get("vi") is not None:
            indicators["version_iri"] = r["vi"]
        if r.get("v") is not None:
            indicators["version_info"] = r["v"]

    return indicators


class VersionIndicatorComparison(Enum):
    First = "first"
    Second = "second"
    Neither = "neither"
    CantCalculate = "cant_calculate"


def _modified_date_as_date(value: datetime.date | Literal) -> datetime.date:
    """Compare calendar dates, interpreting an RDF year as January 1 of that year.

    Times and timezone offsets are ignored, consistent with date-only comparison.
    """
    if isinstance(value, Literal):
        if value.datatype == XSD.gYear:
            year = re.fullmatch(r"([+-]?\d{4,})(?:Z|[+-]\d{2}:\d{2})?", str(value))
            if year is None:
                raise ValueError(f"Invalid xsd:gYear modified date: {value}")
            return datetime.date(int(year[1]), 1, 1)
        value = value.toPython()
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    raise TypeError(f"Unsupported modified date: {value!r}")


def compare_version_indicators(first: dict, second: dict) -> VersionIndicatorComparison:
    """Compares Modified Date, Version IRI & Version info for each and returns latest"""

    """Even weighted aggregate score for each version indicator"""
    first_score = 0
    second_score = 0
    has_modified_date_comparison = first.get("modified_date") and second.get(
        "modified_date"
    )
    has_version_iri_comparison = first.get("version_iri") and second.get("version_iri")
    has_version_info_comparison = first.get("version_info") and second.get(
        "version_info"
    )

    if (
        not has_modified_date_comparison
        and not has_version_iri_comparison
        and not has_version_info_comparison
    ):
        return VersionIndicatorComparison.CantCalculate

    if has_modified_date_comparison:
        first_date = _modified_date_as_date(first["modified_date"])
        second_date = _modified_date_as_date(second["modified_date"])
        if first_date > second_date:
            first_score += 1
        elif first_date == second_date:
            pass
        else:
            second_score += 1

    if has_version_iri_comparison:
        if str(first["version_iri"]) > str(second["version_iri"]):
            first_score += 1
        elif str(first["version_iri"]) == str(second["version_iri"]):
            pass
        else:
            second_score += 1

    if has_version_info_comparison:
        if str(first["version_info"]) > str(second["version_info"]):
            first_score += 1
        elif str(first["version_info"]) == str(second["version_info"]):
            pass
        else:
            second_score += 1

    # TODO: add test for file_size, Git version etc.

    if first_score > second_score:
        return VersionIndicatorComparison.First
    elif second_score == first_score:
        return VersionIndicatorComparison.Neither
    else:
        return VersionIndicatorComparison.Second


def which_is_more_recent(
    version_indicators: dict,
    sparql_endpoint: str = None,
    http_client: httpx2.Client | None = None,
) -> VersionIndicatorComparison:
    """Tests to see if the given artifact is more recent than a previously stored copy of its content"""

    remote = get_version_indicators_sparql(
        version_indicators["main_entity"], sparql_endpoint, http_client
    )

    return compare_version_indicators(version_indicators, remote)


def denormalise_artifacts(manifest: Path | tuple[Path, Path, Graph]) -> dict:
    """Extracts all the artifacts from a Manifest.

    Returns a dict of:

    Artifact path,
    Main Entity,
    Conformance Claims
    Date Modified
    Version IRI
    Version Info
    Role
    Version Indicators"""
    manifest_data = get_manifest_paths_and_graph(manifest)
    artifacts_info = _get_manifest_artifact_metadata(manifest_data)
    for artifact, metadata in artifacts_info.items():
        if metadata["role"] in [MRR.CatalogueData, MRR.ResourceData]:
            get_version_indicators_local(manifest_data, artifact, metadata)
    return artifacts_info


def _get_manifest_artifact_metadata(manifest: tuple[Path, Path, Graph]) -> dict:
    """Read manifest declarations without opening or validating the artifacts."""
    artifacts_info = {}

    _, _, manifest_graph = manifest

    # for each artifact, get what we can directly from the Manifest
    q = """
        PREFIX dcterms: <http://purl.org/dc/terms/>
        PREFIX mrr: <https://prez.dev/ManifestResourceRoles/>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        PREFIX prez: <https://prez.dev/>
        PREFIX prof: <http://www.w3.org/ns/dx/prof/>
        PREFIX schema: <https://schema.org/>

        SELECT ?a ?me ?cc ?atype ?sync ?dm ?vi ?v ?r
        WHERE {
            # if the Resource has a Blank Node artifact, it must provide the Main Entity IRI
            {
                ?x 
                    prof:hasArtifact ?bn ;
                    prof:hasRole ?r ;
                .
                
                ?bn 
                    schema:mainEntity ?me ;
                    schema:contentLocation ?a ;
                .
                
                OPTIONAL {
                    ?bn dcterms:conformsTo ?cc_local .
                }
                
                OPTIONAL {
                    ?x dcterms:conformsTo ?cc_resource .
                }
                
                OPTIONAL {
                    ?bn schema:additionalType ?atype_local .
                }
                
                OPTIONAL {
                    ?x schema:additionalType ?atype_resource .
                }
                
                OPTIONAL {
                    ?bn prez:sync ?sync_local .
                }
                
                OPTIONAL {
                    ?x prez:sync ?sync_resource .
                }                
                
                OPTIONAL {
                    ?bn schema:dateModified ?dm .
                } 
                
                OPTIONAL {
                    ?bn owl:versionIRI ?vi .
                }
                
                OPTIONAL {
                    ?bn owl:versionInfo|schema:version ?v .
                }     
                
                BIND(COALESCE(?cc_local, ?cc_resource) AS ?cc)
                
                BIND(COALESCE(?atype_local, ?atype_resource) AS ?atype)
                
                BIND(COALESCE(?sync_local, ?sync_resource) AS ?sync)
                   
                FILTER isBLANK(?bn)
                FILTER NOT EXISTS { ?x prez:ignore true }
            }
            UNION 
            {
                ?x 
                    prof:hasArtifact ?a ;
                    prof:hasRole ?r ;
                .

                OPTIONAL {
                    ?x schema:mainEntity ?me .
                }

                OPTIONAL {
                    ?x dcterms:modified|schema:dateModified ?dm .
                }

                OPTIONAL {
                    ?x owl:versionIRI ?vi .
                }

                OPTIONAL {
                    ?x owl:versionInfo|schema:version ?v .
                }
                
                OPTIONAL {
                    ?x dcterms:conformsTo ?cc .
                }
                
                OPTIONAL {
                    ?x schema:additionalType ?atype .
                }
                
                OPTIONAL {
                    ?x prez:sync ?sync .
                } 
                
                FILTER isLITERAL(?a)
                FILTER NOT EXISTS { ?x prez:ignore true }
            }
        }
        """

    for r in query(
        manifest_graph, q, return_format="python", return_bindings_only=True
    ):
        artifact = path_or_url(r["a"])
        files = get_files_from_artifact(manifest, Literal(artifact))

        for file in files:
            me = URIRef(r["me"]) if r.get("me") is not None else None
            role = URIRef(r["r"])
            dm = r["dm"] if r.get("dm") is not None else None
            vi = r["vi"] if r.get("vi") is not None else None
            v = r["v"] if r.get("v") is not None else None
            cc = URIRef(r["cc"]) if r.get("cc") is not None else None
            atype = URIRef(r["atype"]) if r.get("atype") is not None else None
            # A manifest query can return several class bindings for one file.
            additional_types = artifacts_info.get(file, {}).get("additional_types", [])
            if atype is not None and atype not in additional_types:
                additional_types.append(atype)
            if r.get("sync") is not None:
                sync = False if r["sync"] == "false" else True
            else:
                sync = True

            artifacts_info[file] = {
                "main_entity": me,
                "role": role,
                "modified_date": dm,
                "version_iri": vi,
                "version_info": v,
                "file_size": None,
                "conformance_claim": cc,
                "additional_types": additional_types,
                "sync": sync,
            }

    return artifacts_info


def artifact_file_name_from_graph_id(graph_id: str) -> str:
    s = graph_id.replace("://", "--")
    s = s.replace("/", "-")
    s = s.replace("#", "--")
    return s + ".ttl"


def store_remote_artifact_locally(
    manifest: Path | tuple[Path, Path, Graph],
    sparql_endpoint: str,
    graph_id: str,
    http_client: httpx2.Client | None = None,
) -> Graph:
    """Writes a remote graph to a local file and registers that file as a Resource in the given Manifest.

    Only the Resource Role ResourceData is supported."""
    manifest_path, manifest_root, manifest_graph = get_manifest_paths_and_graph(
        manifest
    )
    q = """
        CONSTRUCT {
            ?s ?p ?o
        }
        WHERE {
            GRAPH <xxx> {
                ?s ?p ?o
            }
        }
        """.replace("xxx", graph_id)
    r = query(sparql_endpoint, q, http_client=http_client, return_format="python")
    artifact_path = str(artifact_file_name_from_graph_id(graph_id))
    r.serialize(destination=manifest_root / artifact_path, format="longturtle")

    new_manifest_graph = Graph()
    new_manifest_graph += manifest_graph

    for m in new_manifest_graph.subjects(RDF.type, PREZ.Manifest):
        new_r = BNode()
        for r in new_manifest_graph.objects(m, PROF.hasResource):
            if (r, PROF.hasRole, MRR.ResourceData) in new_manifest_graph:
                new_r = r

        a = BNode()
        new_manifest_graph.add(
            (
                a,
                SDO.contentLocation,
                Literal(artifact_path),  # relative to manifest_root
            )
        )
        new_manifest_graph.add((a, SDO.mainEntity, URIRef(graph_id)))
        new_manifest_graph.add((new_r, PROF.hasArtifact, a))
        new_manifest_graph.add(
            (new_r, PROF.hasRole, MRR.ResourceData)  # only one supported for now
        )
        new_manifest_graph.add((m, PROF.hasResource, new_r))

    return new_manifest_graph


def update_local_artifact(
    manifest: Path | tuple[Path, Path, Graph],
    artifact_path: Path,
    sparql_endpoint: str,
    graph_id: str,
    http_client: httpx2.Client | None = None,
):
    manifest_path, manifest_root, manifest_graph = get_manifest_paths_and_graph(
        manifest
    )
    q = """
        CONSTRUCT {
            ?s ?p ?o
        }
        WHERE {
            GRAPH <xxx> {
                ?s ?p ?o
            }
        }
        """.replace("xxx", graph_id)
    r = query(sparql_endpoint, q, http_client=http_client, return_format="python")
    r.serialize(destination=artifact_path, format="longturtle")


def get_background_graph(manifest: Path | tuple[Path, Path, Graph]) -> Graph:
    """Returns the contents of all Manifest resources with role *CatalogueAndResourceLabels as a graph"""
    background_graph = Graph()

    # can't use get_manifest_paths_and_graph here as it uses validate
    manifest_path = manifest
    manifest_root = Path(manifest).parent.resolve()
    manifest_graph = load_graph(manifest)

    for resource in manifest_graph.objects(None, PROF.hasResource):
        if resource_is_ignored(manifest_graph, resource):
            continue
        for role in manifest_graph.objects(resource, PROF.hasRole):
            # The data files & background - must be processed after Catalogue
            if role in [
                MRR.CompleteCatalogueAndResourceLabels,
                MRR.IncompleteCatalogueAndResourceLabels,
            ]:
                for artifact in manifest_graph.objects(resource, PROF.hasArtifact):
                    for file in get_files_from_artifact(
                        (manifest_path, manifest_root, manifest_graph), artifact
                    ):
                        if not file.is_file():
                            raise ValueError(
                                f"The artifact {file} in Manifest {manifest} is not a file"
                            )

                        if str(file.name).endswith(".ttl"):
                            background_graph += load_graph(file)

    return background_graph


def make_dateModified(time: bool = False) -> Literal:
    from datetime import datetime

    from rdflib.namespace import XSD

    if time:
        v = datetime.today().isoformat()[:19]
        t = XSD.dateTime
    else:
        v = datetime.today().isoformat()[:10]
        t = XSD.date

    return Literal(v, datatype=t)
