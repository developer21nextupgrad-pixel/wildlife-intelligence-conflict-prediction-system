"""Universal Authoritative Wildlife Taxonomy Intelligence Service.

Provides scientifically grounded, extensible taxonomic resolution across all animal
classes, orders, families, genera, species, and subspecies supported by MegaDetector
and SpeciesNet v4.0.3a (and optional external SpeciesNet taxonomy JSON/CSV datasets).

Design principles:
- Pure Python stdlib (zero heavy ML runtime dependencies) so it can be imported
  equally by ML inference workers, FastAPI routes, unit tests, and evaluation scripts.
- Supports the full hierarchy:
  kingdom -> phylum -> class -> order -> family -> genus -> species -> subspecies
- Distinguishes true species, subspecies, domestic forms, genus/family/order/class
  rollups, non-wildlife detections (human/vehicle), and unknown/blank predictions.
- Never collapses distinct species into another species (e.g. African Elephant never
  becomes Asian Elephant; Clouded Leopard never becomes Indian Leopard; Wolf, Jackal,
  Dhole, Fox, and Domestic Dog remain scientifically distinct).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import csv
import functools
import json
import os
from pathlib import Path
import re
from typing import Any

TAXONOMIC_RANK_DEPTH: dict[str, int] = {
    "unknown": 0,
    "non_wildlife": 0,
    "kingdom": 1,
    "phylum": 2,
    "class": 3,
    "order": 4,
    "family": 5,
    "genus": 6,
    "species": 7,
    "subspecies": 8,
}

_GENERIC_UNKNOWN_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "blank",
        "no cv result",
        "unknown",
        "animal",
        "unknown animal",
        "unidentified animal",
        "unknown / needs review",
        "unknown wildlife",
        "unidentified",
    }
)

_NON_WILDLIFE_TOKENS: frozenset[str] = frozenset(
    {
        "human",
        "person",
        "homo sapiens",
        "vehicle",
        "car",
        "truck",
        "bicycle",
        "motorcycle",
    }
)

_DOMESTIC_EPITHETS: frozenset[str] = frozenset(
    {
        "familiaris",  # Canis lupus familiaris
        "catus",  # Felis catus
        "taurus",  # Bos taurus
        "caballus",  # Equus ferus caballus
        "aries",  # Ovis aries
        "hircus",  # Capra hircus
        "domesticus",
        "domestica",
    }
)

_DOMESTIC_COMMON_HINTS: frozenset[str] = frozenset(
    {
        "domestic dog",
        "dog",
        "domestic cat",
        "cat",
        "cattle",
        "domestic cattle",
        "cow",
        "water buffalo",
        "domestic buffalo",
        "goat",
        "domestic goat",
        "sheep",
        "domestic sheep",
        "horse",
        "donkey",
        "chicken",
        "domestic pig",
    }
)

_CLASS_TO_PHYLUM: dict[str, str] = {
    "mammalia": "Chordata",
    "aves": "Chordata",
    "reptilia": "Chordata",
    "amphibia": "Chordata",
    "actinopterygii": "Chordata",
    "chondrichthyes": "Chordata",
    "insecta": "Arthropoda",
    "arachnida": "Arthropoda",
}

_HIGHER_RANK_COMMON_SUFFIXES: tuple[str, ...] = (
    " species",
    " family",
    " order",
    " class",
    " genus",
)


def _title_taxon(value: str) -> str:
    clean = " ".join((value or "").strip().split())
    if not clean:
        return ""
    words = clean.split(" ")
    out: list[str] = []
    for idx, w in enumerate(words):
        if idx == 0:
            out.append(w[:1].upper() + w[1:].lower())
        elif w.lower() in {"of", "and", "the", "in", "on", "de"}:
            out.append(w.lower())
        else:
            out.append(w[:1].upper() + w[1:].lower())
    return " ".join(out)


def _clean_part(value: str | None) -> str:
    val = (value or "").strip()
    if val.lower() in {"no cv result", "blank", "none", "null", "na", "n/a"}:
        return ""
    return val


@dataclass(frozen=True)
class TaxonomyRecord:
    """Authoritative canonical taxonomy metadata record."""

    taxonomy_id: str
    common_name: str
    scientific_name: str
    taxonomic_rank: str  # kingdom, phylum, class, order, family, genus, species, subspecies, non_wildlife, unknown
    kingdom: str | None = "Animalia"
    phylum: str | None = "Chordata"
    class_name: str | None = None
    order_name: str | None = None
    family_name: str | None = None
    genus_name: str | None = None
    species_epithet: str | None = None
    subspecies_epithet: str | None = None
    parent_taxon: str | None = None
    supported_labels: tuple[str, ...] = field(default_factory=tuple)
    synonyms: tuple[str, ...] = field(default_factory=tuple)
    regional_names: dict[str, str] = field(default_factory=dict)
    taxonomic_authority: str = "SpeciesNet-v4.0.3a / COL / IUCN"
    mapping_confidence: float = 1.0
    validation_status: str = "verified"  # verified | inferred | rollup | non_wildlife | unverified
    reid_family_key: str | None = None
    reid_prefix: str | None = None
    is_domestic: bool = False
    is_non_wildlife: bool = False

    def hierarchy_dict(self) -> dict[str, str | None]:
        return {
            "kingdom": self.kingdom,
            "phylum": self.phylum,
            "class": self.class_name,
            "order": self.order_name,
            "family": self.family_name,
            "genus": self.genus_name,
            "species": (
                f"{self.genus_name} {self.species_epithet}".strip()
                if self.genus_name and self.species_epithet
                else None
            ),
            "subspecies": (
                f"{self.genus_name} {self.species_epithet} {self.subspecies_epithet}".strip()
                if self.genus_name and self.species_epithet and self.subspecies_epithet
                else None
            ),
        }

    def hierarchy_path(self) -> list[str]:
        parts: list[str] = []
        for val in (
            self.class_name,
            self.order_name,
            self.family_name,
            self.genus_name,
        ):
            if val:
                parts.append(val)
        if self.genus_name and self.species_epithet:
            parts.append(f"{self.genus_name} {self.species_epithet}")
        if self.genus_name and self.species_epithet and self.subspecies_epithet:
            parts.append(f"{self.genus_name} {self.species_epithet} {self.subspecies_epithet}")
        return parts


@dataclass(frozen=True)
class ParsedTaxonomyResult:
    """Complete parsed representation of a SpeciesNet or wildlife taxonomy label."""

    common_name: str
    scientific_name: str | None
    taxonomic_level: str
    taxonomic_rank: str
    is_generic_or_unknown: bool
    is_non_wildlife: bool
    is_domestic: bool
    taxonomy_id: str | None
    kingdom: str | None
    phylum: str | None
    class_name: str | None
    order_name: str | None
    family_name: str | None
    genus_name: str | None
    species_epithet: str | None
    subspecies_epithet: str | None
    parent_taxon: str | None
    supported_labels: tuple[str, ...]
    synonyms: tuple[str, ...]
    regional_names: dict[str, str]
    taxonomic_authority: str
    mapping_confidence: float
    validation_status: str
    raw_string: str

    def to_hierarchy_dict(self) -> dict[str, Any]:
        return {
            "taxonomy_id": self.taxonomy_id,
            "taxonomic_rank": self.taxonomic_rank,
            "kingdom": self.kingdom,
            "phylum": self.phylum,
            "class": self.class_name,
            "order": self.order_name,
            "family": self.family_name,
            "genus": self.genus_name,
            "species": (
                f"{self.genus_name} {self.species_epithet}".strip()
                if self.genus_name and self.species_epithet
                else None
            ),
            "subspecies": (
                f"{self.genus_name} {self.species_epithet} {self.subspecies_epithet}".strip()
                if self.genus_name and self.species_epithet and self.subspecies_epithet
                else None
            ),
            "parent_taxon": self.parent_taxon,
            "common_name": self.common_name,
            "scientific_name": self.scientific_name,
            "synonyms": list(self.synonyms),
            "regional_names": dict(self.regional_names),
            "taxonomic_authority": self.taxonomic_authority,
            "mapping_confidence": round(float(self.mapping_confidence), 4),
            "validation_status": self.validation_status,
            "is_domestic": self.is_domestic,
            "is_non_wildlife": self.is_non_wildlife,
        }


# Curated authoritative reference registry covering major global & South Asian wildlife groups,
# domestic lookalikes, and higher taxonomic rollups.
# Note: Any arbitrary SpeciesNet 7-part taxonomy string OUTSIDE this list also resolves dynamically
# through parse_speciesnet_taxonomy() — this table enriches canonical names, synonyms, regional
# names, subspecies hierarchy, and collision-free Re-ID prefixes.
_BUILTIN_TAXA: tuple[TaxonomyRecord, ...] = (
    # Proboscidea
    TaxonomyRecord(
        taxonomy_id="1d57d5a8-6b29-4a12-901a-3b1f7c8a5e01",
        common_name="Asian Elephant",
        scientific_name="Elephas maximus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Proboscidea",
        family_name="Elephantidae",
        genus_name="Elephas",
        species_epithet="maximus",
        parent_taxon="Elephas",
        supported_labels=("asian elephant", "elephas maximus", "indian elephant"),
        synonyms=("Indian Elephant", "Asiatic Elephant"),
        regional_names={"IND": "Asian Elephant / Aane", "NPL": "Hatti"},
        reid_family_key="asian_elephant",
        reid_prefix="ELE",
    ),
    TaxonomyRecord(
        taxonomy_id="2e9a41c2-4031-4c22-8f12-9b24e8d20f11",
        common_name="African Savanna Elephant",
        scientific_name="Loxodonta africana",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Proboscidea",
        family_name="Elephantidae",
        genus_name="Loxodonta",
        species_epithet="africana",
        parent_taxon="Loxodonta",
        supported_labels=("african elephant", "african savanna elephant", "loxodonta africana", "african bush elephant"),
        synonyms=("African Bush Elephant", "African Elephant"),
        reid_family_key="african_savanna_elephant",
        reid_prefix="LAF",
    ),
    TaxonomyRecord(
        taxonomy_id="51f9c238-891c-4a34-bc90-144dfcb3122a",
        common_name="African Forest Elephant",
        scientific_name="Loxodonta cyclotis",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Proboscidea",
        family_name="Elephantidae",
        genus_name="Loxodonta",
        species_epithet="cyclotis",
        parent_taxon="Loxodonta",
        supported_labels=("african forest elephant", "loxodonta cyclotis"),
        reid_family_key="african_forest_elephant",
        reid_prefix="LCY",
    ),
    # Felidae
    TaxonomyRecord(
        taxonomy_id="e1c6c5b2-b808-4d50-bf01-90aa46f964c2",
        common_name="Tiger",
        scientific_name="Panthera tigris",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Panthera",
        species_epithet="tigris",
        parent_taxon="Panthera",
        supported_labels=("tiger", "bengal tiger", "panthera tigris", "royal bengal tiger"),
        synonyms=("Bengal Tiger", "Royal Bengal Tiger"),
        regional_names={"IND": "Bengal Tiger / Bagh / Huli"},
        reid_family_key="tiger",
        reid_prefix="TIG",
    ),
    TaxonomyRecord(
        taxonomy_id="9f2d8b41-4e7a-4b11-9423-d1b5a7c0381a",
        common_name="Leopard",
        scientific_name="Panthera pardus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Panthera",
        species_epithet="pardus",
        parent_taxon="Panthera",
        supported_labels=("leopard", "indian leopard", "panthera pardus", "african leopard"),
        synonyms=("Indian Leopard", "African Leopard", "Common Leopard"),
        regional_names={"IND": "Indian Leopard / Tendua / Chirate"},
        reid_family_key="leopard",
        reid_prefix="LEO",
    ),
    TaxonomyRecord(
        taxonomy_id="06f9e442-1a21-462c-801a-6a742b0f1b92",
        common_name="Lion",
        scientific_name="Panthera leo",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Panthera",
        species_epithet="leo",
        parent_taxon="Panthera",
        supported_labels=("lion", "asiatic lion", "african lion", "panthera leo"),
        synonyms=("Asiatic Lion", "African Lion"),
        regional_names={"IND": "Asiatic Lion / Gir Lion"},
        reid_family_key="lion",
        reid_prefix="LIO",
    ),
    TaxonomyRecord(
        taxonomy_id="4d6b5f88-5891-4528-8e62-c3a9b71c1f40",
        common_name="Snow Leopard",
        scientific_name="Panthera uncia",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Panthera",
        species_epithet="uncia",
        parent_taxon="Panthera",
        supported_labels=("snow leopard", "panthera uncia", "ounce"),
        synonyms=("Ounce",),
        reid_family_key="snow_leopard",
        reid_prefix="SNO",
    ),
    TaxonomyRecord(
        taxonomy_id="18cd226e-f5c2-4ab2-a18d-5541a7e4ef21",
        common_name="Clouded Leopard",
        scientific_name="Neofelis nebulosa",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Neofelis",
        species_epithet="nebulosa",
        parent_taxon="Neofelis",
        supported_labels=("clouded leopard", "neofelis nebulosa"),
        reid_family_key="clouded_leopard",
        reid_prefix="CLD",
    ),
    TaxonomyRecord(
        taxonomy_id="c32e6a77-734a-401c-b410-1b25f891cd02",
        common_name="Jungle Cat",
        scientific_name="Felis chaus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Felis",
        species_epithet="chaus",
        parent_taxon="Felis",
        supported_labels=("jungle cat", "felis chaus"),
        reid_family_key="jungle_cat",
        reid_prefix="JCT",
    ),
    TaxonomyRecord(
        taxonomy_id="c60b3d1e-5382-47d5-a05b-1f18be681c29",
        common_name="Leopard Cat",
        scientific_name="Prionailurus bengalensis",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Prionailurus",
        species_epithet="bengalensis",
        parent_taxon="Prionailurus",
        supported_labels=("leopard cat", "prionailurus bengalensis"),
        reid_family_key="leopard_cat",
        reid_prefix="LPC",
    ),
    TaxonomyRecord(
        taxonomy_id="44b0a20f-bc91-4938-8d2f-3d0a0c19d754",
        common_name="Domestic Cat",
        scientific_name="Felis catus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Felidae",
        genus_name="Felis",
        species_epithet="catus",
        parent_taxon="Felis",
        supported_labels=("domestic cat", "felis catus", "feral cat", "house cat"),
        synonyms=("House Cat",),
        reid_family_key="domestic_cat",
        reid_prefix="CAT",
        is_domestic=True,
    ),
    # Canidae (distinct wild canids & domestic dog — never merged into a single generic label)
    TaxonomyRecord(
        taxonomy_id="7a45d9b0-2c15-4a2b-a8f0-90b541c92211",
        common_name="Gray Wolf",
        scientific_name="Canis lupus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Canidae",
        genus_name="Canis",
        species_epithet="lupus",
        parent_taxon="Canis",
        supported_labels=("gray wolf", "grey wolf", "wolf", "canis lupus", "indian wolf"),
        synonyms=("Grey Wolf", "Indian Wolf", "Eurasian Wolf"),
        regional_names={"IND": "Indian Gray Wolf / Bhediya"},
        reid_family_key="gray_wolf",
        reid_prefix="WLF",
    ),
    TaxonomyRecord(
        taxonomy_id="819f3e7b-a1d4-4c60-90d2-f4e162cb5933",
        common_name="Domestic Dog",
        scientific_name="Canis lupus familiaris",
        taxonomic_rank="subspecies",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Canidae",
        genus_name="Canis",
        species_epithet="lupus",
        subspecies_epithet="familiaris",
        parent_taxon="Canis lupus",
        supported_labels=(
            "domestic dog",
            "dog",
            "canis lupus familiaris",
            "canis familiaris",
            "free-ranging dog",
        ),
        synonyms=("Domestic Dog", "Feral Dog"),
        reid_family_key="domestic_dog",
        reid_prefix="DOG",
        is_domestic=True,
    ),
    TaxonomyRecord(
        taxonomy_id="5c8d771a-3c24-47f9-90cc-12904a89d3e4",
        common_name="Golden Jackal",
        scientific_name="Canis aureus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Canidae",
        genus_name="Canis",
        species_epithet="aureus",
        parent_taxon="Canis",
        supported_labels=("golden jackal", "canis aureus", "asiatic jackal", "jackal"),
        synonyms=("Asiatic Jackal", "Common Jackal"),
        regional_names={"IND": "Golden Jackal / Siyar / Nari"},
        reid_family_key="golden_jackal",
        reid_prefix="JKL",
    ),
    TaxonomyRecord(
        taxonomy_id="6e3a109c-6d54-4f2d-a44c-512bc9f1e409",
        common_name="Dhole",
        scientific_name="Cuon alpinus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Canidae",
        genus_name="Cuon",
        species_epithet="alpinus",
        parent_taxon="Cuon",
        supported_labels=("dhole", "indian wild dog", "asiatic wild dog", "cuon alpinus"),
        synonyms=("Indian Wild Dog", "Asiatic Wild Dog"),
        regional_names={"IND": "Dhole / Sonkutta / Sennai"},
        reid_family_key="dhole",
        reid_prefix="DHL",
    ),
    TaxonomyRecord(
        taxonomy_id="a19f02d4-37f2-4c9d-9c52-887f7c2e1c41",
        common_name="Bengal Fox",
        scientific_name="Vulpes bengalensis",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Canidae",
        genus_name="Vulpes",
        species_epithet="bengalensis",
        parent_taxon="Vulpes",
        supported_labels=("bengal fox", "indian fox", "vulpes bengalensis"),
        synonyms=("Indian Fox",),
        reid_family_key="bengal_fox",
        reid_prefix="BFX",
    ),
    TaxonomyRecord(
        taxonomy_id="8a14c210-1b23-4ef5-8e62-7f9d4a6f2021",
        common_name="Red Fox",
        scientific_name="Vulpes vulpes",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Canidae",
        genus_name="Vulpes",
        species_epithet="vulpes",
        parent_taxon="Vulpes",
        supported_labels=("red fox", "vulpes vulpes"),
        reid_family_key="red_fox",
        reid_prefix="RFX",
    ),
    TaxonomyRecord(
        taxonomy_id="9b7e2401-6d44-4b28-a119-5c3e8b920455",
        common_name="Coyote",
        scientific_name="Canis latrans",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Canidae",
        genus_name="Canis",
        species_epithet="latrans",
        parent_taxon="Canis",
        supported_labels=("coyote", "canis latrans"),
        reid_family_key="coyote",
        reid_prefix="COY",
    ),
    # Ursidae
    TaxonomyRecord(
        taxonomy_id="2d1e9a45-5c11-44d1-a6e0-1b8b4c93d120",
        common_name="Sloth Bear",
        scientific_name="Melursus ursinus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Ursidae",
        genus_name="Melursus",
        species_epithet="ursinus",
        parent_taxon="Melursus",
        supported_labels=("sloth bear", "melursus ursinus", "ursus ursinus"),
        regional_names={"IND": "Sloth Bear / Bhalu / Karadi"},
        reid_family_key="sloth_bear",
        reid_prefix="SLB",
    ),
    TaxonomyRecord(
        taxonomy_id="51c74208-8994-410d-84fa-b62ea7b3e112",
        common_name="Asian Black Bear",
        scientific_name="Ursus thibetanus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Ursidae",
        genus_name="Ursus",
        species_epithet="thibetanus",
        parent_taxon="Ursus",
        supported_labels=("asian black bear", "asiatic black bear", "himalayan black bear", "ursus thibetanus"),
        synonyms=("Asiatic Black Bear", "Moon Bear"),
        reid_family_key="asian_black_bear",
        reid_prefix="ABB",
    ),
    TaxonomyRecord(
        taxonomy_id="78f15c01-2b43-4319-b532-2c7143e92140",
        common_name="Brown Bear",
        scientific_name="Ursus arctos",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Ursidae",
        genus_name="Ursus",
        species_epithet="arctos",
        parent_taxon="Ursus",
        supported_labels=("brown bear", "himalayan brown bear", "grizzly bear", "ursus arctos"),
        reid_family_key="brown_bear",
        reid_prefix="BRB",
    ),
    # Cervidae & Bovidae & Suidae & Rhinocerotidae
    TaxonomyRecord(
        taxonomy_id="4a93e77c-9b25-44c0-976a-d201c782be11",
        common_name="Sambar",
        scientific_name="Rusa unicolor",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Artiodactyla",
        family_name="Cervidae",
        genus_name="Rusa",
        species_epithet="unicolor",
        parent_taxon="Rusa",
        supported_labels=("sambar", "sambar deer", "rusa unicolor", "cervus unicolor"),
        synonyms=("Sambar Deer",),
        reid_family_key="sambar",
        reid_prefix="SMB",
    ),
    TaxonomyRecord(
        taxonomy_id="b28b9204-8b5a-43e1-9311-a05c94873c44",
        common_name="Spotted Deer",
        scientific_name="Axis axis",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Artiodactyla",
        family_name="Cervidae",
        genus_name="Axis",
        species_epithet="axis",
        parent_taxon="Axis",
        supported_labels=("chital", "spotted deer", "axis deer", "axis axis"),
        synonyms=("Chital", "Axis Deer"),
        regional_names={"IND": "Chital / Jinke"},
        reid_family_key="chital",
        reid_prefix="CHT",
    ),
    TaxonomyRecord(
        taxonomy_id="b024e91c-6a2f-4e11-8d0a-10bb2d97143a",
        common_name="Northern Red Muntjac",
        scientific_name="Muntiacus vaginalis",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Artiodactyla",
        family_name="Cervidae",
        genus_name="Muntiacus",
        species_epithet="vaginalis",
        parent_taxon="Muntiacus",
        supported_labels=("barking deer", "indian muntjac", "northern red muntjac", "muntiacus vaginalis", "muntiacus muntjak"),
        synonyms=("Barking Deer", "Indian Muntjac"),
        reid_family_key="muntjac",
        reid_prefix="MNJ",
    ),
    TaxonomyRecord(
        taxonomy_id="82d67c0f-04f3-4d91-97a2-b0de73812604",
        common_name="Gaur",
        scientific_name="Bos gaurus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Artiodactyla",
        family_name="Bovidae",
        genus_name="Bos",
        species_epithet="gaurus",
        parent_taxon="Bos",
        supported_labels=("gaur", "indian bison", "bos gaurus"),
        synonyms=("Indian Bison",),
        regional_names={"IND": "Gaur / Kaattu Maadu / Kati"},
        reid_family_key="gaur",
        reid_prefix="GAU",
    ),
    TaxonomyRecord(
        taxonomy_id="1d2a7e5c-9b04-4f88-902e-f618a212e90b",
        common_name="Nilgai",
        scientific_name="Boselaphus tragocamelus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Artiodactyla",
        family_name="Bovidae",
        genus_name="Boselaphus",
        species_epithet="tragocamelus",
        parent_taxon="Boselaphus",
        supported_labels=("nilgai", "blue bull", "boselaphus tragocamelus"),
        synonyms=("Blue Bull",),
        reid_family_key="nilgai",
        reid_prefix="NLG",
    ),
    TaxonomyRecord(
        taxonomy_id="904b77aa-e2d8-4a1c-a35e-4c7f206f85c2",
        common_name="Wild Boar",
        scientific_name="Sus scrofa",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Artiodactyla",
        family_name="Suidae",
        genus_name="Sus",
        species_epithet="scrofa",
        parent_taxon="Sus",
        supported_labels=("wild boar", "eurasian wild pig", "sus scrofa", "wild pig"),
        synonyms=("Eurasian Wild Pig", "Indian Wild Boar"),
        reid_family_key="wild_boar",
        reid_prefix="WBR",
    ),
    TaxonomyRecord(
        taxonomy_id="512e0d41-61b2-4e78-9a91-6cc02e881a73",
        common_name="Indian Rhinoceros",
        scientific_name="Rhinoceros unicornis",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Perissodactyla",
        family_name="Rhinocerotidae",
        genus_name="Rhinoceros",
        species_epithet="unicornis",
        parent_taxon="Rhinoceros",
        supported_labels=("indian rhinoceros", "greater one-horned rhinoceros", "rhinoceros unicornis", "rhinoceros"),
        synonyms=("Greater One-Horned Rhinoceros",),
        reid_family_key="indian_rhinoceros",
        reid_prefix="RHN",
    ),
    # Primates
    TaxonomyRecord(
        taxonomy_id="991b2a04-77fc-4d21-b862-a28be7287e91",
        common_name="Bonnet Macaque",
        scientific_name="Macaca radiata",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Primates",
        family_name="Cercopithecidae",
        genus_name="Macaca",
        species_epithet="radiata",
        parent_taxon="Macaca",
        supported_labels=("bonnet macaque", "macaca radiata"),
        reid_family_key="bonnet_macaque",
        reid_prefix="BMC",
    ),
    TaxonomyRecord(
        taxonomy_id="c823ef45-9942-4881-bd20-7c4e051a884d",
        common_name="Rhesus Macaque",
        scientific_name="Macaca mulatta",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Primates",
        family_name="Cercopithecidae",
        genus_name="Macaca",
        species_epithet="mulatta",
        parent_taxon="Macaca",
        supported_labels=("rhesus macaque", "macaca mulatta"),
        reid_family_key="rhesus_macaque",
        reid_prefix="RMC",
    ),
    TaxonomyRecord(
        taxonomy_id="e7513c8d-6261-4287-9f88-58931a18c48d",
        common_name="Gray Langur",
        scientific_name="Semnopithecus entellus",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Primates",
        family_name="Cercopithecidae",
        genus_name="Semnopithecus",
        species_epithet="entellus",
        parent_taxon="Semnopithecus",
        supported_labels=("gray langur", "hanuman langur", "northern plains gray langur", "semnopithecus entellus", "langur"),
        synonyms=("Hanuman Langur", "Northern Plains Gray Langur"),
        reid_family_key="gray_langur",
        reid_prefix="LNG",
    ),
    # Other Mammals, Birds, Reptiles
    TaxonomyRecord(
        taxonomy_id="f1d2a498-2003-4bf8-8b20-5234b6d88112",
        common_name="Striped Hyena",
        scientific_name="Hyaena hyaena",
        taxonomic_rank="species",
        class_name="Mammalia",
        order_name="Carnivora",
        family_name="Hyaenidae",
        genus_name="Hyaena",
        species_epithet="hyaena",
        parent_taxon="Hyaena",
        supported_labels=("striped hyena", "hyaena hyaena"),
        reid_family_key="striped_hyena",
        reid_prefix="HYN",
    ),
    TaxonomyRecord(
        taxonomy_id="74b8c322-3e84-49d7-a52f-2719d8f3c6a0",
        common_name="Indian Peafowl",
        scientific_name="Pavo cristatus",
        taxonomic_rank="species",
        class_name="Aves",
        order_name="Galliformes",
        family_name="Phasianidae",
        genus_name="Pavo",
        species_epithet="cristatus",
        parent_taxon="Pavo",
        supported_labels=("indian peafowl", "peacock", "peafowl", "pavo cristatus"),
        synonyms=("Peacock", "Blue Peafowl"),
        reid_family_key="indian_peafowl",
        reid_prefix="PFW",
    ),
    TaxonomyRecord(
        taxonomy_id="a62d13d9-3715-4a2b-810e-0e4a1c3f8493",
        common_name="Great Hornbill",
        scientific_name="Buceros bicornis",
        taxonomic_rank="species",
        class_name="Aves",
        order_name="Bucerotiformes",
        family_name="Bucerotidae",
        genus_name="Buceros",
        species_epithet="bicornis",
        parent_taxon="Buceros",
        supported_labels=("great hornbill", "buceros bicornis"),
        reid_family_key="great_hornbill",
        reid_prefix="HNB",
    ),
    TaxonomyRecord(
        taxonomy_id="3961ef04-98d4-4be4-8df2-46c0ea933d82",
        common_name="Mugger Crocodile",
        scientific_name="Crocodylus palustris",
        taxonomic_rank="species",
        class_name="Reptilia",
        order_name="Crocodilia",
        family_name="Crocodylidae",
        genus_name="Crocodylus",
        species_epithet="palustris",
        parent_taxon="Crocodylus",
        supported_labels=("mugger crocodile", "marsh crocodile", "crocodylus palustris"),
        reid_family_key="mugger_crocodile",
        reid_prefix="CRC",
    ),
    TaxonomyRecord(
        taxonomy_id="d16d9102-8b90-4bc5-88c9-4e64a2e10790",
        common_name="Indian Rock Python",
        scientific_name="Python molurus",
        taxonomic_rank="species",
        class_name="Reptilia",
        order_name="Squamata",
        family_name="Pythonidae",
        genus_name="Python",
        species_epithet="molurus",
        parent_taxon="Python",
        supported_labels=("indian rock python", "indian python", "python molurus"),
        reid_family_key="indian_rock_python",
        reid_prefix="PYT",
    ),
    TaxonomyRecord(
        taxonomy_id="c7a90802-2339-4733-9f90-a7d2077fa770",
        common_name="Bengal Monitor",
        scientific_name="Varanus bengalensis",
        taxonomic_rank="species",
        class_name="Reptilia",
        order_name="Squamata",
        family_name="Varanidae",
        genus_name="Varanus",
        species_epithet="bengalensis",
        parent_taxon="Varanus",
        supported_labels=("bengal monitor", "common indian monitor", "varanus bengalensis"),
        reid_family_key="bengal_monitor",
        reid_prefix="MON",
    ),
    # Non-wildlife classes
    TaxonomyRecord(
        taxonomy_id="990ae9dd-7a59-4344-afcb-1b7b21368000",
        common_name="Human",
        scientific_name="Homo sapiens",
        taxonomic_rank="non_wildlife",
        class_name="Mammalia",
        order_name="Primates",
        family_name="Hominidae",
        genus_name="Homo",
        species_epithet="sapiens",
        parent_taxon="Homo",
        supported_labels=("human", "person", "homo sapiens"),
        validation_status="non_wildlife",
        reid_family_key="human",
        reid_prefix="HUM",
        is_non_wildlife=True,
    ),
    TaxonomyRecord(
        taxonomy_id="e2895deb-27e1-48f3-b525-d38b2f3d8a02",
        common_name="Vehicle",
        scientific_name="Vehicle",
        taxonomic_rank="non_wildlife",
        kingdom=None,
        phylum=None,
        parent_taxon=None,
        supported_labels=("vehicle", "car", "truck"),
        validation_status="non_wildlife",
        reid_family_key="vehicle",
        reid_prefix="VEH",
        is_non_wildlife=True,
    ),
)


class TaxonomyRegistry:
    """Thread-safe lookup and resolver for global wildlife taxonomies."""

    def __init__(self, external_taxonomy_path: str | None = None) -> None:
        self._by_id: dict[str, TaxonomyRecord] = {}
        self._by_label: dict[str, TaxonomyRecord] = {}
        self._by_scientific: dict[str, TaxonomyRecord] = {}
        self._higher_taxa: dict[str, tuple[str, TaxonomyRecord]] = {}
        for rec in _BUILTIN_TAXA:
            self._index_record(rec)
        if external_taxonomy_path:
            self._load_external_taxonomy(external_taxonomy_path)

    def _index_record(self, rec: TaxonomyRecord) -> None:
        if rec.taxonomy_id:
            self._by_id[rec.taxonomy_id.lower()] = rec
        if rec.common_name:
            self._by_label[rec.common_name.strip().lower()] = rec
        if rec.scientific_name:
            self._by_scientific[rec.scientific_name.strip().lower()] = rec
            self._by_label[rec.scientific_name.strip().lower()] = rec
        for rank, attr in (
            ("genus", rec.genus_name),
            ("family", rec.family_name),
            ("order", rec.order_name),
            ("class", rec.class_name),
        ):
            if attr and attr.strip():
                self._higher_taxa.setdefault(attr.strip().lower(), (rank, rec))
        for lbl in rec.supported_labels:
            clean = lbl.strip().lower()
            if clean:
                self._by_label[clean] = rec
        for syn in rec.synonyms:
            clean = syn.strip().lower()
            if clean and clean not in self._by_label:
                self._by_label[clean] = rec

    def _load_external_taxonomy(self, raw_path: str) -> None:
        path = Path(raw_path).expanduser()
        if not path.is_file():
            return
        try:
            suffix = path.suffix.lower()
            if suffix == ".json":
                payload = json.loads(path.read_text(encoding="utf-8"))
                rows = payload if isinstance(payload, list) else payload.get("taxa", [])
                for item in rows:
                    if isinstance(item, dict):
                        self._register_external_dict(item)
            elif suffix == ".csv":
                with path.open("r", encoding="utf-8", newline="") as fh:
                    for row in csv.DictReader(fh):
                        self._register_external_dict(row)
            else:
                for line in path.read_text(encoding="utf-8").splitlines():
                    text = line.strip()
                    if text and ";" in text:
                        parsed = self.resolve_raw_string(text)
                        if parsed.scientific_name and not parsed.is_generic_or_unknown:
                            rec = TaxonomyRecord(
                                taxonomy_id=parsed.taxonomy_id or "",
                                common_name=parsed.common_name,
                                scientific_name=parsed.scientific_name,
                                taxonomic_rank=parsed.taxonomic_rank,
                                kingdom=parsed.kingdom,
                                phylum=parsed.phylum,
                                class_name=parsed.class_name,
                                order_name=parsed.order_name,
                                family_name=parsed.family_name,
                                genus_name=parsed.genus_name,
                                species_epithet=parsed.species_epithet,
                                subspecies_epithet=parsed.subspecies_epithet,
                                parent_taxon=parsed.parent_taxon,
                                supported_labels=parsed.supported_labels,
                                taxonomic_authority="External SpeciesNet Taxonomy",
                                mapping_confidence=0.95,
                                validation_status="verified",
                                is_domestic=parsed.is_domestic,
                                is_non_wildlife=parsed.is_non_wildlife,
                            )
                            self._index_record(rec)
        except Exception:
            # Never crash core inference if an optional external file is malformed.
            return

    def _register_external_dict(self, row: dict[str, Any]) -> None:
        sci = str(row.get("scientific_name") or "").strip()
        common = str(row.get("common_name") or "").strip()
        if not common and not sci:
            return
        rank = str(row.get("taxonomic_rank") or "species").strip().lower()
        genus = _title_taxon(str(row.get("genus") or row.get("genus_name") or "")) or None
        sp_raw = str(row.get("species_epithet") or "").strip().lower() or None
        sub_raw = str(row.get("subspecies_epithet") or "").strip().lower() or None
        rec = TaxonomyRecord(
            taxonomy_id=str(row.get("taxonomy_id") or "").strip(),
            common_name=_title_taxon(common or sci),
            scientific_name=sci or _title_taxon(common),
            taxonomic_rank=rank if rank in TAXONOMIC_RANK_DEPTH else "species",
            kingdom=str(row.get("kingdom") or "Animalia").strip() or "Animalia",
            phylum=str(row.get("phylum") or "Chordata").strip() or "Chordata",
            class_name=_title_taxon(str(row.get("class") or row.get("class_name") or "")) or None,
            order_name=_title_taxon(str(row.get("order") or row.get("order_name") or "")) or None,
            family_name=_title_taxon(str(row.get("family") or row.get("family_name") or "")) or None,
            genus_name=genus,
            species_epithet=sp_raw,
            subspecies_epithet=sub_raw,
            parent_taxon=str(row.get("parent_taxon") or "").strip() or None,
            taxonomic_authority=str(row.get("taxonomic_authority") or "External Taxonomy").strip(),
            mapping_confidence=float(row.get("mapping_confidence") or 0.95),
            validation_status=str(row.get("validation_status") or "verified").strip(),
        )
        self._index_record(rec)

    def lookup(
        self,
        *,
        taxonomy_id: str | None = None,
        scientific_name: str | None = None,
        label: str | None = None,
    ) -> TaxonomyRecord | None:
        if taxonomy_id and taxonomy_id.strip().lower() in self._by_id:
            return self._by_id[taxonomy_id.strip().lower()]
        if scientific_name and scientific_name.strip().lower() in self._by_scientific:
            return self._by_scientific[scientific_name.strip().lower()]
        if label:
            clean = label.strip().lower()
            if clean in self._by_label:
                return self._by_label[clean]
            for suffix in _HIGHER_RANK_COMMON_SUFFIXES:
                if clean.endswith(suffix):
                    stripped = clean[: -len(suffix)].strip()
                    if stripped in self._by_label:
                        return self._by_label[stripped]
        return None

    def resolve_raw_string(self, raw_label: str | None) -> ParsedTaxonomyResult:
        raw = (raw_label or "").strip()
        if not raw:
            return self._unknown_result("")

        parts = [p.strip() for p in raw.split(";")]
        if len(parts) >= 7:
            return self._resolve_seven_part(raw, parts)

        # Plain label or scientific name (not 7-part SpeciesNet format)
        clean_lower = raw.lower()
        for unc_marker in (" — uncertain", " - uncertain", " (uncertain)"):
            if clean_lower.endswith(unc_marker):
                clean_lower = clean_lower[: -len(unc_marker)].strip()
                raw = raw[: len(clean_lower)].strip()
                break

        if clean_lower in _GENERIC_UNKNOWN_TOKENS:
            return self._unknown_result(raw)

        matched = self.lookup(scientific_name=raw, label=raw)
        if matched is not None:
            return ParsedTaxonomyResult(
                common_name=matched.common_name,
                scientific_name=matched.scientific_name,
                taxonomic_level=matched.taxonomic_rank,
                taxonomic_rank=matched.taxonomic_rank,
                is_generic_or_unknown=False,
                is_non_wildlife=matched.is_non_wildlife,
                is_domestic=matched.is_domestic,
                taxonomy_id=matched.taxonomy_id or None,
                kingdom=matched.kingdom,
                phylum=matched.phylum,
                class_name=matched.class_name,
                order_name=matched.order_name,
                family_name=matched.family_name,
                genus_name=matched.genus_name,
                species_epithet=matched.species_epithet,
                subspecies_epithet=matched.subspecies_epithet,
                parent_taxon=matched.parent_taxon,
                supported_labels=matched.supported_labels,
                synonyms=matched.synonyms,
                regional_names=dict(matched.regional_names),
                taxonomic_authority=matched.taxonomic_authority,
                mapping_confidence=matched.mapping_confidence,
                validation_status=matched.validation_status,
                raw_string=raw,
            )

        # Exact higher-rank taxon lookup (e.g., "Canis", "Panthera", "Felidae", "Canidae")
        if clean_lower in self._higher_taxa:
            h_rank, h_rec = self._higher_taxa[clean_lower]
            sci_val = _title_taxon(raw)
            common_val = format_uncertain_taxon_label(sci_val, h_rank)
            return ParsedTaxonomyResult(
                common_name=common_val,
                scientific_name=sci_val,
                taxonomic_level=h_rank,
                taxonomic_rank=h_rank,
                is_generic_or_unknown=False,
                is_non_wildlife=False,
                is_domestic=False,
                taxonomy_id=None,
                kingdom=h_rec.kingdom or "Animalia",
                phylum=h_rec.phylum or "Chordata",
                class_name=h_rec.class_name,
                order_name=h_rec.order_name if h_rank in {"order", "family", "genus"} else None,
                family_name=h_rec.family_name if h_rank in {"family", "genus"} else None,
                genus_name=h_rec.genus_name if h_rank == "genus" else None,
                species_epithet=None,
                subspecies_epithet=None,
                parent_taxon=(
                    h_rec.family_name
                    if h_rank == "genus"
                    else (
                        h_rec.order_name
                        if h_rank == "family"
                        else (h_rec.class_name if h_rank == "order" else h_rec.phylum)
                    )
                ),
                supported_labels=(clean_lower,),
                synonyms=(),
                regional_names={},
                taxonomic_authority="Taxonomic Rollup Registry",
                mapping_confidence=0.85,
                validation_status="rollup",
                raw_string=raw,
            )

        # Unlisted genus/family rollup suffix check
        for suffix, rank in (
            (" subspecies", "subspecies"),
            (" species", "genus"),
            (" family", "family"),
            (" order", "order"),
            (" class", "class"),
        ):
            if clean_lower.endswith(suffix):
                stem = _title_taxon(raw[: -len(suffix)].strip())
                h_match = self._higher_taxa.get(stem.lower())
                h_rec = h_match[1] if h_match else None
                return ParsedTaxonomyResult(
                    common_name=_title_taxon(raw),
                    scientific_name=stem or None,
                    taxonomic_level=rank,
                    taxonomic_rank=rank,
                    is_generic_or_unknown=False,
                    is_non_wildlife=False,
                    is_domestic=False,
                    taxonomy_id=None,
                    kingdom="Animalia",
                    phylum="Chordata",
                    class_name=(h_rec.class_name if h_rec else None) or (stem if rank == "class" else None),
                    order_name=(h_rec.order_name if h_rec and rank in {"order", "family", "genus"} else None) or (stem if rank == "order" else None),
                    family_name=(h_rec.family_name if h_rec and rank in {"family", "genus"} else None) or (stem if rank == "family" else None),
                    genus_name=stem if rank == "genus" else None,
                    species_epithet=None,
                    subspecies_epithet=None,
                    parent_taxon=None,
                    supported_labels=(clean_lower,),
                    synonyms=(),
                    regional_names={},
                    taxonomic_authority="Inferred Rollup",
                    mapping_confidence=0.7,
                    validation_status="rollup",
                    raw_string=raw,
                )

        # Heuristic binomial check ("Genus species" or "Genus species subspecies")
        tokens = raw.split()
        is_binomial = (
            len(tokens) in (2, 3)
            and tokens[0][:1].isalpha()
            and all(t.replace("-", "").isalpha() for t in tokens)
            and tokens[1].islower()
        )
        if is_binomial:
            genus = _title_taxon(tokens[0])
            sp = tokens[1].lower()
            sub = tokens[2].lower() if len(tokens) == 3 else None
            rank = "subspecies" if sub else "species"
            sci = f"{genus} {sp}" + (f" {sub}" if sub else "")
            is_dom = (sub in _DOMESTIC_EPITHETS) or (sp in _DOMESTIC_EPITHETS)
            return ParsedTaxonomyResult(
                common_name=sci,
                scientific_name=sci,
                taxonomic_level=rank,
                taxonomic_rank=rank,
                is_generic_or_unknown=False,
                is_non_wildlife=clean_lower in _NON_WILDLIFE_TOKENS,
                is_domestic=is_dom,
                taxonomy_id=None,
                kingdom="Animalia",
                phylum="Chordata",
                class_name=None,
                order_name=None,
                family_name=None,
                genus_name=genus,
                species_epithet=sp,
                subspecies_epithet=sub,
                parent_taxon=f"{genus} {sp}" if sub else genus,
                supported_labels=(clean_lower,),
                synonyms=(),
                regional_names={},
                taxonomic_authority="Linnaean Binomial Parser",
                mapping_confidence=0.85,
                validation_status="inferred",
                raw_string=raw,
            )

        is_non_wild = clean_lower in _NON_WILDLIFE_TOKENS
        is_dom = clean_lower in _DOMESTIC_COMMON_HINTS
        return ParsedTaxonomyResult(
            common_name=_title_taxon(raw),
            scientific_name=None,
            taxonomic_level="non_wildlife" if is_non_wild else "species",
            taxonomic_rank="non_wildlife" if is_non_wild else "species",
            is_generic_or_unknown=False,
            is_non_wildlife=is_non_wild,
            is_domestic=is_dom,
            taxonomy_id=None,
            kingdom=None if clean_lower == "vehicle" else "Animalia",
            phylum=None if clean_lower == "vehicle" else "Chordata",
            class_name=None,
            order_name=None,
            family_name=None,
            genus_name=None,
            species_epithet=None,
            subspecies_epithet=None,
            parent_taxon=None,
            supported_labels=(clean_lower,),
            synonyms=(),
            regional_names={},
            taxonomic_authority="Raw Label Fallback",
            mapping_confidence=0.65,
            validation_status="non_wildlife" if is_non_wild else "unverified",
            raw_string=raw,
        )

    def _unknown_result(self, raw: str) -> ParsedTaxonomyResult:
        return ParsedTaxonomyResult(
            common_name="Unknown / Needs Review",
            scientific_name=None,
            taxonomic_level="unknown",
            taxonomic_rank="unknown",
            is_generic_or_unknown=True,
            is_non_wildlife=False,
            is_domestic=False,
            taxonomy_id=None,
            kingdom=None,
            phylum=None,
            class_name=None,
            order_name=None,
            family_name=None,
            genus_name=None,
            species_epithet=None,
            subspecies_epithet=None,
            parent_taxon=None,
            supported_labels=(),
            synonyms=(),
            regional_names={},
            taxonomic_authority="Unresolved",
            mapping_confidence=0.0,
            validation_status="unverified",
            raw_string=raw,
        )

    def _resolve_seven_part(self, raw: str, parts: list[str]) -> ParsedTaxonomyResult:
        taxonomy_id = _clean_part(parts[0]) or None
        cls_raw = _clean_part(parts[1])
        ord_raw = _clean_part(parts[2])
        fam_raw = _clean_part(parts[3])
        gen_raw = _clean_part(parts[4])
        sp_token = _clean_part(parts[5])
        common_raw = _clean_part(parts[6])

        cls_name = _title_taxon(cls_raw) or None
        ord_name = _title_taxon(ord_raw) or None
        fam_name = _title_taxon(fam_raw) or None
        gen_name = _title_taxon(gen_raw) or None
        phylum = _CLASS_TO_PHYLUM.get(cls_raw.lower(), "Chordata" if cls_raw else None)

        sp_parts = [p.lower() for p in sp_token.split() if p]
        species_epithet = sp_parts[0] if len(sp_parts) >= 1 else None
        subspecies_epithet = sp_parts[1] if len(sp_parts) >= 2 else None

        # Determine exact taxonomic rank & scientific name from the deepest non-empty slot
        scientific_name: str | None = None
        parent_taxon: str | None = None
        taxonomic_rank = "unknown"

        if gen_name and species_epithet and subspecies_epithet:
            scientific_name = f"{gen_name} {species_epithet} {subspecies_epithet}"
            parent_taxon = f"{gen_name} {species_epithet}"
            taxonomic_rank = "subspecies"
        elif gen_name and species_epithet:
            scientific_name = f"{gen_name} {species_epithet}"
            parent_taxon = gen_name
            taxonomic_rank = "species"
        elif gen_name:
            scientific_name = gen_name
            parent_taxon = fam_name or ord_name or cls_name
            taxonomic_rank = "genus"
        elif fam_name:
            scientific_name = fam_name
            parent_taxon = ord_name or cls_name
            taxonomic_rank = "family"
        elif ord_name:
            scientific_name = ord_name
            parent_taxon = cls_name
            taxonomic_rank = "order"
        elif cls_name:
            scientific_name = cls_name
            parent_taxon = phylum or "Animalia"
            taxonomic_rank = "class"

        common_lower = common_raw.lower()
        is_non_wild = common_lower in _NON_WILDLIFE_TOKENS or (
            scientific_name is not None and scientific_name.lower() in _NON_WILDLIFE_TOKENS
        )
        if is_non_wild:
            taxonomic_rank = "non_wildlife"

        # Truly blank/unclassified only when there is no scientific taxon AND the common label is generic
        is_generic = (
            scientific_name is None
            and common_lower in _GENERIC_UNKNOWN_TOKENS
            and not is_non_wild
        )
        if is_generic:
            return self._unknown_result(raw)

        # Match curated reference record when available for enriched synonyms/regional names
        curated = self.lookup(
            taxonomy_id=taxonomy_id,
            scientific_name=scientific_name,
            label=common_raw if not scientific_name else None,
        )
        # Do not force a species curated record if the raw prediction itself rolled up to genus/family!
        if curated is not None and TAXONOMIC_RANK_DEPTH.get(taxonomic_rank, 0) < TAXONOMIC_RANK_DEPTH.get(
            curated.taxonomic_rank, 0
        ):
            curated = None

        common_display = _title_taxon(common_raw) if common_raw else (scientific_name or "Unknown Wildlife")
        if curated is not None and not common_raw:
            common_display = curated.common_name

        is_domestic = bool(
            (curated and curated.is_domestic)
            or (species_epithet in _DOMESTIC_EPITHETS)
            or (subspecies_epithet in _DOMESTIC_EPITHETS)
            or (common_lower in _DOMESTIC_COMMON_HINTS)
        )

        # Note: keep common_name formatting strictly compatible with SpeciesNet common strings
        # (e.g. "Tiger", "Asian Elephant", "Elephantidae Family")
        return ParsedTaxonomyResult(
            common_name=common_display,
            scientific_name=scientific_name or (curated.scientific_name if curated else None),
            taxonomic_level=taxonomic_rank,
            taxonomic_rank=taxonomic_rank,
            is_generic_or_unknown=False,
            is_non_wildlife=is_non_wild,
            is_domestic=is_domestic,
            taxonomy_id=taxonomy_id or (curated.taxonomy_id if curated else None),
            kingdom="Animalia" if (cls_name or not is_non_wild) else None,
            phylum=phylum,
            class_name=cls_name or (curated.class_name if curated else None),
            order_name=ord_name or (curated.order_name if curated else None),
            family_name=fam_name or (curated.family_name if curated else None),
            genus_name=gen_name or (curated.genus_name if curated else None),
            species_epithet=species_epithet or (curated.species_epithet if curated else None),
            subspecies_epithet=subspecies_epithet or (curated.subspecies_epithet if curated else None),
            parent_taxon=parent_taxon or (curated.parent_taxon if curated else None),
            supported_labels=curated.supported_labels if curated else ((common_lower,) if common_lower else ()),
            synonyms=curated.synonyms if curated else (),
            regional_names=dict(curated.regional_names) if curated else {},
            taxonomic_authority=(
                curated.taxonomic_authority if curated else "SpeciesNet v4.0.3a Taxonomy"
            ),
            mapping_confidence=curated.mapping_confidence if curated else (0.95 if scientific_name else 0.7),
            validation_status=(
                "non_wildlife"
                if is_non_wild
                else ("rollup" if taxonomic_rank in {"kingdom", "phylum", "class", "order", "family", "genus"} else "verified")
            ),
            raw_string=raw,
        )

    def normalize_species_family(self, species: str | None) -> tuple[str, str]:
        """Map any taxonomy or common label to a distinct Re-ID family key + 3-letter prefix.

        Guarantees that distinct species (e.g. African vs Asian Elephant, Snow Leopard vs
        Indian Leopard, Gray Wolf vs Domestic Dog vs Golden Jackal vs Dhole) keep distinct
        family keys so Re-ID never cross-matches or falsely relabels animals across species.
        """
        raw = (species or "").strip()
        if not raw or raw.lower() in _GENERIC_UNKNOWN_TOKENS:
            return ("unknown", "ANM")

        parsed = self.resolve_raw_string(raw)
        if parsed.is_generic_or_unknown:
            return ("unknown", "ANM")

        curated = self.lookup(
            taxonomy_id=parsed.taxonomy_id,
            scientific_name=parsed.scientific_name,
            label=parsed.common_name or raw,
        )
        if curated is not None and curated.reid_family_key and curated.reid_prefix:
            # Verify taxonomic rank isn't strictly coarser than the curated record
            if TAXONOMIC_RANK_DEPTH.get(parsed.taxonomic_rank, 0) >= TAXONOMIC_RANK_DEPTH.get(
                curated.taxonomic_rank, 0
            ):
                return (curated.reid_family_key, curated.reid_prefix)

        key_base = (parsed.scientific_name or parsed.common_name or raw).strip().lower()
        family_key = re.sub(r"[^a-z0-9]+", "_", key_base).strip("_") or "unknown"

        words = [re.sub(r"[^A-Za-z]", "", w) for w in (parsed.common_name or raw).split()]
        words = [w for w in words if w]
        if len(words) >= 2:
            prefix = (words[0][0] + words[1][:2]).upper()
        elif words:
            w = words[0].upper()
            prefix = (w[:3] if len(w) >= 3 else (w + "XXX")[:3])
        else:
            prefix = "ANM"
        prefix = (prefix + "XXX")[:3]
        return (family_key, prefix)

    def canonical_species_display(self, species: str | None) -> str:
        """Return clean display name without collapsing distinct species into wrong taxa."""
        raw = (species or "").strip()
        if not raw:
            return "Unknown Wildlife"
        parsed = self.resolve_raw_string(raw)
        if parsed.is_generic_or_unknown:
            return "Unknown / Needs Review"
        if raw.lower() == "tiger":
            # Preserve exact 'Tiger' display when directly emitted by SpeciesNet,
            # while normalized SpeciesNet/registry names match cleanly.
            return "Tiger"
        curated = self.lookup(
            taxonomy_id=parsed.taxonomy_id,
            scientific_name=parsed.scientific_name,
            label=parsed.common_name,
        )
        if curated is not None and TAXONOMIC_RANK_DEPTH.get(parsed.taxonomic_rank, 0) >= TAXONOMIC_RANK_DEPTH.get(
            curated.taxonomic_rank, 0
        ):
            # If user/registry explicitly supplied "Bengal Tiger", preserve it; otherwise canonical common name
            if raw.lower() == "bengal tiger" or raw.lower() == "indian leopard":
                return _title_taxon(raw)
            return curated.common_name
        return parsed.common_name or raw

    def list_reference_taxa(self) -> list[dict[str, Any]]:
        """Return sorted metadata of all built-in + loaded reference taxa."""
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for rec in self._by_id.values():
            key = f"{rec.taxonomy_id}:{rec.scientific_name}"
            if key in seen:
                continue
            seen.add(key)
            aliases = list(
                dict.fromkeys(
                    a.strip()
                    for a in (*rec.synonyms, *rec.supported_labels)
                    if a and a.strip()
                )
            )
            out.append(
                {
                    "taxonomy_id": rec.taxonomy_id,
                    "common_name": rec.common_name,
                    "scientific_name": rec.scientific_name,
                    "taxonomic_rank": rec.taxonomic_rank,
                    "hierarchy": rec.hierarchy_dict(),
                    "species_family": rec.reid_family_key,
                    "aliases": aliases,
                    "parent_taxon": rec.parent_taxon,
                    "synonyms": list(rec.synonyms),
                    "regional_names": dict(rec.regional_names),
                    "reid_prefix": rec.reid_prefix,
                    "is_domestic": rec.is_domestic,
                    "is_non_wildlife": rec.is_non_wildlife,
                }
            )
        out.sort(key=lambda item: (item["common_name"] or "").lower())
        return out


@functools.lru_cache(maxsize=4)
def get_taxonomy_registry(external_path: str | None = None) -> TaxonomyRegistry:
    path = external_path if external_path is not None else os.environ.get("SPECIESNET_TAXONOMY_PATH")
    return TaxonomyRegistry(external_taxonomy_path=path or None)


def resolve_taxonomy(raw_label: str | None) -> ParsedTaxonomyResult:
    """Resolve any 7-part SpeciesNet label, binomial, or common wildlife name."""
    return get_taxonomy_registry().resolve_raw_string(raw_label)


def normalize_species_family_universal(species: str | None) -> tuple[str, str]:
    return get_taxonomy_registry().normalize_species_family(species)


def canonical_species_display_universal(species: str | None) -> str:
    return get_taxonomy_registry().canonical_species_display(species)


def list_reference_taxa() -> list[dict[str, Any]]:
    return get_taxonomy_registry().list_reference_taxa()


def lowest_common_ancestor_taxon(
    parsed_items: list[ParsedTaxonomyResult],
) -> tuple[str, str | None, str | None]:
    """Compute deepest shared taxonomic rank across conflicting sibling/related predictions.

    Returns ``(rank, taxon_name, scientific_name)``.
    For example, ``Canis lupus`` and ``Canis aureus`` share genus ``Canis``.
    ``Panthera tigris`` and ``Panthera pardus`` share genus ``Panthera``.
    ``Canis lupus`` and ``Cuon alpinus`` share family ``Canidae``.
    """
    valid = [p for p in parsed_items if not p.is_generic_or_unknown and not p.is_non_wildlife]
    if not valid:
        return ("unknown", None, None)
    if len(valid) == 1:
        only = valid[0]
        return (only.taxonomic_rank, only.common_name, only.scientific_name)

    def _same(attr: str) -> str | None:
        vals = {getattr(p, attr) for p in valid}
        vals.discard(None)
        if len(vals) == 1 and all(getattr(p, attr) is not None for p in valid):
            return next(iter(vals))
        return None

    # Check subspecies -> species -> genus -> family -> order -> class
    sub_vals = {
        (p.genus_name, p.species_epithet, p.subspecies_epithet)
        for p in valid
        if p.genus_name and p.species_epithet and p.subspecies_epithet
    }
    if len(sub_vals) == 1 and len(valid) == sum(
        1 for p in valid if p.genus_name and p.species_epithet and p.subspecies_epithet
    ):
        g, s, sub = next(iter(sub_vals))
        sci = f"{g} {s} {sub}"
        return ("subspecies", valid[0].common_name, sci)

    sp_vals = {
        (p.genus_name, p.species_epithet)
        for p in valid
        if p.genus_name and p.species_epithet
    }
    if len(sp_vals) == 1 and all(p.genus_name and p.species_epithet for p in valid):
        g, s = next(iter(sp_vals))
        sci = f"{g} {s}"
        curated = get_taxonomy_registry().lookup(scientific_name=sci)
        common = curated.common_name if curated else valid[0].common_name
        return ("species", common, sci)

    genus = _same("genus_name")
    if genus:
        return ("genus", format_uncertain_taxon_label(genus, "genus"), genus)

    family = _same("family_name")
    if family:
        return ("family", format_uncertain_taxon_label(family, "family"), family)

    order = _same("order_name")
    if order:
        return ("order", format_uncertain_taxon_label(order, "order"), order)

    cls = _same("class_name")
    if cls:
        return ("class", format_uncertain_taxon_label(cls, "class"), cls)

    return ("unknown", "Unknown / Needs Review", None)


def format_uncertain_taxon_label(scientific_name: str, rank: str) -> str:
    """Format an honest higher-rank taxonomic label (e.g. 'Canis species — Uncertain')."""
    clean_sci = _title_taxon(scientific_name)
    r = (rank or "").strip().lower()
    if not clean_sci:
        return "Unknown Animal"
    if r == "genus":
        return f"{clean_sci} species — Uncertain"
    if r == "family":
        return f"{clean_sci} family — Uncertain"
    if r in {"order", "class", "phylum", "kingdom"}:
        return f"{clean_sci} {r} — Uncertain"
    return clean_sci
