"""空間インデックス（R-tree）."""

import geopandas as gpd
import numpy as np
from scipy.spatial import cKDTree
from typing import List, Tuple
from loguru import logger

# 緯度1度あたりのおおよその距離（メートル）
_METERS_PER_DEGREE_LAT = 111320.0


class SpatialIndex:
    """
    高速な近傍検索のための空間インデックス.

    KD-Treeを使用して、指定距離内のアメニティを効率的に検索します。
    """

    def __init__(self, amenities: gpd.GeoDataFrame):
        """
        初期化.

        Args:
            amenities: アメニティGeoDataFrame
        """
        if amenities.empty:
            raise ValueError("Empty amenities GeoDataFrame")

        self.amenities = amenities.copy()

        # 緯度・経度を取得
        lats = np.array([geom.y for geom in amenities.geometry])
        lons = np.array([geom.x for geom in amenities.geometry])

        # 経度方向は緯度に応じて縮むため、基準緯度でのcosを使って
        # メートル単位の平面座標に変換する（南北・東西で歪みのない距離計算のため）
        self._ref_lat_rad = np.radians(lats.mean())

        self.coords = self._to_meters(lats, lons)

        # KD-Tree構築（メートル単位の座標）
        self.tree = cKDTree(self.coords)

        logger.info(f"SpatialIndex built: {len(amenities)} amenities")

    def _to_meters(self, lat, lon) -> np.ndarray:
        """緯度経度をメートル単位の平面座標（北向きy, 東向きx）に変換."""
        y_m = np.asarray(lat) * _METERS_PER_DEGREE_LAT
        x_m = np.asarray(lon) * _METERS_PER_DEGREE_LAT * np.cos(self._ref_lat_rad)
        return np.stack([y_m, x_m], axis=-1)

    def find_within_radius(
        self,
        point: Tuple[float, float],
        radius_meters: float
    ) -> gpd.GeoDataFrame:
        """
        指定距離内のアメニティを検索.

        Args:
            point: (lat, lon) タプル
            radius_meters: 検索半径（メートル）

        Returns:
            距離内のアメニティGeoDataFrame
        """
        lat, lon = point
        query_point = self._to_meters(lat, lon)

        # KD-Treeで検索（メートル単位なのでradius_metersをそのまま使える）
        indices = self.tree.query_ball_point(query_point, radius_meters)

        if not indices:
            return gpd.GeoDataFrame()

        # 該当するアメニティを返す
        return self.amenities.iloc[indices].copy()

    def find_nearest(
        self,
        point: Tuple[float, float],
        k: int = 1,
        amenity_type: str = None
    ) -> gpd.GeoDataFrame:
        """
        最近傍のアメニティを検索.

        Args:
            point: (lat, lon) タプル
            k: 取得する件数
            amenity_type: アメニティタイプでフィルタ（オプション）

        Returns:
            最近傍のアメニティGeoDataFrame
        """
        lat, lon = point
        query_point = self._to_meters(lat, lon)

        # タイプでフィルタ
        if amenity_type:
            filtered = self.amenities[
                self.amenities['amenity_type'] == amenity_type
            ]

            if filtered.empty:
                return gpd.GeoDataFrame()

            # フィルタ後の座標（メートル単位）
            lats_filtered = np.array([geom.y for geom in filtered.geometry])
            lons_filtered = np.array([geom.x for geom in filtered.geometry])
            coords_filtered = self._to_meters(lats_filtered, lons_filtered)
            tree_filtered = cKDTree(coords_filtered)

            distances, indices = tree_filtered.query(query_point, k=k)

            return filtered.iloc[indices].copy()

        else:
            # 全体から検索
            distances, indices = self.tree.query(query_point, k=k)

            return self.amenities.iloc[indices].copy()

    def count_within_radius(
        self,
        point: Tuple[float, float],
        radius_meters: float,
        amenity_type: str = None
    ) -> int:
        """
        指定距離内のアメニティ数をカウント.

        Args:
            point: (lat, lon) タプル
            radius_meters: 検索半径（メートル）
            amenity_type: アメニティタイプでフィルタ（オプション）

        Returns:
            アメニティ数
        """
        amenities_within = self.find_within_radius(point, radius_meters)

        if amenity_type:
            amenities_within = amenities_within[
                amenities_within['amenity_type'] == amenity_type
            ]

        return len(amenities_within)
