from __future__ import annotations
from typing import Optional, List, TYPE_CHECKING
from sqlalchemy import Integer, String, Float, ForeignKey, CheckConstraint, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .base import Base, TimestampMixin

# "The recommended best practice is to separate the values in a list with space vertical bar
# space ( | )" (dwc:recordedBy). TaxonWorks splits on "|" too (DwcAgent, SPLIT_BY).
PEOPLE_SEPARATOR = " | "

if TYPE_CHECKING:
    from .person import Person


class CollectingEventCollector(Base, TimestampMixin):
    """The second, third … collector of an event; the first is
    ``CollectingEvent.recorded_by_id`` (migration 0077, with the triggers that keep the two
    consistent). Written only by ``events._set_further_collectors``."""

    __tablename__ = "collecting_event_collector"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    collecting_event_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("collecting_event.id", ondelete="CASCADE"), nullable=False)
    person_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("person.id", ondelete="RESTRICT"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("position >= 2", name="ck_cec_position"),
        UniqueConstraint("collecting_event_id", "person_id", name="uq_cec_person"),
        UniqueConstraint("collecting_event_id", "position", name="uq_cec_position"),
        Index("ix_cec_person_id", "person_id"),
    )

    person: Mapped["Person"] = relationship("Person", lazy="joined")


class CollectingEvent(Base, TimestampMixin):
    """Where and when specimens were collected. DwC columns carry dwc: prefix."""

    __tablename__ = "collecting_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    # DwC verbatim label (MaterialEntity term)
    verbatim_label: Mapped[Optional[str]] = mapped_column("dwc:verbatimLabel", String, nullable=True)

    # DwC locality hierarchy: continent → country → stateProvince → (admin region) → county → municipality → locality
    # The administrative levels are controlled vocabularies (FK), editable/mergeable like
    # persons, so the faceted Explore search has consistent values (#40). The DwC strings
    # resolve from name at export; administrative_region has no DwC term (local field).
    continent: Mapped[Optional[str]] = mapped_column("dwc:continent", String, nullable=True)
    country_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("country.id", ondelete="RESTRICT"), nullable=True)
    country_obj: Mapped[Optional["Country"]] = relationship("Country", lazy="select")
    # No dwc:countryCode column: it is derived from country_obj.iso_code at DwC-export and
    # label time (migration 0057). Storing it alongside the FK let `Germany` carry `FR` —
    # the same drift that removed dwc:taxonomicStatus in 0030.
    state_province_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("state_province.id", ondelete="RESTRICT"), nullable=True)
    state_province_obj: Mapped[Optional["StateProvince"]] = relationship("StateProvince", lazy="select")
    administrative_region_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("administrative_region.id", ondelete="RESTRICT"), nullable=True)
    administrative_region_obj: Mapped[Optional["AdministrativeRegion"]] = relationship("AdministrativeRegion", lazy="select")
    county_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("county.id", ondelete="RESTRICT"), nullable=True)
    county_obj: Mapped[Optional["County"]] = relationship("County", lazy="select")
    municipality: Mapped[Optional[str]] = mapped_column("dwc:municipality", String, nullable=True)
    island_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("island.id", ondelete="RESTRICT"), nullable=True)
    island_obj: Mapped[Optional["Island"]] = relationship("Island", lazy="select")
    locality: Mapped[Optional[str]] = mapped_column("dwc:locality", String, nullable=True)
    verbatim_locality: Mapped[Optional[str]] = mapped_column("dwc:verbatimLocality", String, nullable=True)
    location_remarks: Mapped[Optional[str]] = mapped_column("dwc:locationRemarks", String, nullable=True)

    # DwC coordinates
    decimal_latitude: Mapped[Optional[float]] = mapped_column("dwc:decimalLatitude", Float, nullable=True)
    decimal_longitude: Mapped[Optional[float]] = mapped_column("dwc:decimalLongitude", Float, nullable=True)
    geodetic_datum: Mapped[Optional[str]] = mapped_column("dwc:geodeticDatum", String, nullable=True, default="WGS84")
    coordinate_uncertainty_in_meters: Mapped[Optional[float]] = mapped_column("dwc:coordinateUncertaintyInMeters", Float, nullable=True)
    coordinate_precision: Mapped[Optional[float]] = mapped_column("dwc:coordinatePrecision", Float, nullable=True)
    verbatim_coordinates: Mapped[Optional[str]] = mapped_column("dwc:verbatimCoordinates", String, nullable=True)
    verbatim_coordinate_system: Mapped[Optional[str]] = mapped_column("dwc:verbatimCoordinateSystem", String, nullable=True)

    # DwC elevation
    minimum_elevation_in_meters: Mapped[Optional[float]] = mapped_column("dwc:minimumElevationInMeters", Float, nullable=True)
    maximum_elevation_in_meters: Mapped[Optional[float]] = mapped_column("dwc:maximumElevationInMeters", Float, nullable=True)
    verbatim_elevation: Mapped[Optional[str]] = mapped_column("dwc:verbatimElevation", String, nullable=True)

    # DwC georeferencing provenance
    georeferenced_by: Mapped[Optional[str]] = mapped_column("dwc:georeferencedBy", String, nullable=True)
    georeferenced_date: Mapped[Optional[str]] = mapped_column("dwc:georeferencedDate", String, nullable=True)
    georeference_protocol: Mapped[Optional[str]] = mapped_column("dwc:georeferenceProtocol", String, nullable=True)
    georeference_sources: Mapped[Optional[str]] = mapped_column("dwc:georeferenceSources", String, nullable=True)
    georeference_remarks: Mapped[Optional[str]] = mapped_column("dwc:georeferenceRemarks", String, nullable=True)
    georeference_verification_status: Mapped[Optional[str]] = mapped_column("dwc:georeferenceVerificationStatus", String, nullable=True)

    # DwC event
    event_date: Mapped[Optional[str]] = mapped_column("dwc:eventDate", String, nullable=True)
    verbatim_event_date: Mapped[Optional[str]] = mapped_column("dwc:verbatimEventDate", String, nullable=True)
    field_number: Mapped[Optional[str]] = mapped_column("dwc:fieldNumber", String, nullable=True)
    # habitat and samplingProtocol are controlled vocabularies (FK), not free text —
    # editable/mergeable like persons. The DwC strings resolve from name at export.
    habitat_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("habitat.id", ondelete="RESTRICT"), nullable=True)
    habitat_obj: Mapped[Optional["Habitat"]] = relationship("Habitat", lazy="select")
    sampling_protocol_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("sampling_protocol.id", ondelete="RESTRICT"), nullable=True)
    sampling_protocol_obj: Mapped[Optional["SamplingProtocol"]] = relationship("SamplingProtocol", lazy="select")
    recorded_by_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("person.id", ondelete="RESTRICT"), nullable=True)
    recorded_by_person: Mapped[Optional["Person"]] = relationship("Person", lazy="select", foreign_keys="[CollectingEvent.recorded_by_id]")
    # selectin: every list renders "leg. …" and asks the export decision, row by row.
    further_collectors: Mapped[List["CollectingEventCollector"]] = relationship(
        "CollectingEventCollector", lazy="selectin", order_by="CollectingEventCollector.position",
        cascade="all, delete-orphan", passive_deletes=True)
    event_remarks: Mapped[Optional[str]] = mapped_column("dwc:eventRemarks", String, nullable=True)

    # Non-DwC: Phase-3 GIS enrichment (populated by habitat enrichment script)
    habitat_enriched: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # 1 = buffer spans >1 habitat class; 0 = unambiguous; NULL = not yet assessed
    habitat_ambiguous: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Local-only privacy flag (migration 0043). A confidential event withholds its
    # specimens from the DwC export entirely. Never pushed to TaxonWorks.
    confidential: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")

    __table_args__ = (
        CheckConstraint(
            '"dwc:decimalLatitude" IS NULL OR ("dwc:decimalLatitude" >= -90.0 AND "dwc:decimalLatitude" <= 90.0)',
            name="ck_ce_lat_range",
        ),
        CheckConstraint(
            '"dwc:decimalLongitude" IS NULL OR ("dwc:decimalLongitude" >= -180.0 AND "dwc:decimalLongitude" <= 180.0)',
            name="ck_ce_lon_range",
        ),
        CheckConstraint(
            '"dwc:coordinateUncertaintyInMeters" IS NULL OR "dwc:coordinateUncertaintyInMeters" >= 0.0',
            name="ck_ce_uncertainty_positive",
        ),
        CheckConstraint(
            "habitat_ambiguous IS NULL OR habitat_ambiguous IN (0, 1)",
            name="ck_ce_habitat_ambiguous_bool",
        ),
        CheckConstraint("confidential IN (0, 1)", name="ck_ce_confidential"),
    )

    collection_objects: Mapped[List["CollectionObject"]] = relationship(
        "CollectionObject", back_populates="collecting_event"
    )

    @property
    def collectors(self) -> List["Person"]:
        """Everybody in recordedBy, in order. Read this, not ``recorded_by_person`` alone:
        privacy and permits must see the second collector too."""
        first = [self.recorded_by_person] if self.recorded_by_person else []
        return first + [c.person for c in self.further_collectors]

    @property
    def recorded_by(self) -> Optional[str]:
        """``dwc:recordedBy``: the full names, separated as Darwin Core recommends (" | ")."""
        return PEOPLE_SEPARATOR.join(p.full_name for p in self.collectors) or None
