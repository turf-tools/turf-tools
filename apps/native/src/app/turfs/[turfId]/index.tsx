import BottomSheet, { BottomSheetFlatList } from "@gorhom/bottom-sheet";
import { router, useLocalSearchParams } from "expo-router";
import { useAtomValue, useSetAtom } from "jotai";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ActivityIndicator,
  Alert,
  Platform,
  Pressable,
  Text,
  useWindowDimensions,
  View,
} from "react-native";
import type { TurfDataBuilding } from "@turf-tools/db/schema";
import { Check, DoorClosed, UserRound } from "lucide-react-native";
import { TurfMap } from "@/components/map/turf-map";
import { addressCase } from "@/lib/display-case";
import { Pill } from "@/components/pill";
import { useScreenNav } from "@/lib/nav-context";
import {
  type PersonSummary,
  derivePersonSummaries,
  hasResponses,
  isRecorded,
  useCanvassEvents,
} from "@/lib/canvass-events";
import { openSheetAtom } from "@/lib/atoms/sheet";
import { themeAtom } from "@/lib/atoms/theme";
import { useColors } from "@/lib/colors";
import { useTurf } from "@/lib/turf-data";

// Turf List screen — the canvasser's home base for a turf. Renders a map at
// the top and a draggable building list in a bottom sheet. Tapping a pin or
// a list row opens the Building screen.
export default function TurfListScreen() {
  const { turfId } = useLocalSearchParams<{ turfId: string }>();
  const { height: windowHeight } = useWindowDimensions();
  const theme = useAtomValue(themeAtom);
  const isDark = theme === "dark";

  const { meta, data: turfData, indexes, isLoading, error } = useTurf(turfId);

  const events = useCanvassEvents(turfId);
  const allResults = useMemo(() => derivePersonSummaries(events), [events]);

  // Per-building semantic role for the map. Only set for fully-recorded
  // buildings — partials stay uncolored so completion stands out.
  //   "contacted"   — fully recorded AND any person had a response
  //   "unavailable" — fully recorded AND all results are unavailable
  //   absent        — partial or none
  const buildingRoles = useMemo(() => {
    const map = new Map<string, "contacted" | "unavailable">();
    if (!turfData) return map;
    for (const building of turfData.buildings) {
      const persons = building.doors.flatMap((d) => d.persons);
      if (persons.length === 0) continue;
      const allRecorded = persons.every((p) => isRecorded(allResults, p.personId));
      if (!allRecorded) continue;
      const anyResponses = persons.some((p) => hasResponses(allResults, p.personId));
      map.set(building.buildingId, anyResponses ? "contacted" : "unavailable");
    }
    return map;
  }, [allResults, turfData]);

  const sheetRef = useRef<BottomSheet>(null);
  // Two positions: peeking (handle visible above nav) and fully extended.
  const snapPoints = useMemo(() => [40, "92%"], []);

  // Open the sheet when signaled from Building/Person screens.
  const shouldOpenSheet = useAtomValue(openSheetAtom);
  const setOpenSheet = useSetAtom(openSheetAtom);
  useEffect(() => {
    if (shouldOpenSheet) {
      sheetRef.current?.snapToIndex(1);
      setOpenSheet(false);
    }
  }, [shouldOpenSheet, setOpenSheet]);
  const [sheetOpen, setSheetOpen] = useState(false);
  const sheetOpenRef = useRef(false);
  const onSheetChange = useCallback((index: number) => {
    const open = index >= 1;
    sheetOpenRef.current = open;
    setSheetOpen(open);
  }, []);

  const bottomInset = useMemo(() => {
    if (!sheetOpen) return 20;
    return Math.round(windowHeight * 0.92);
  }, [sheetOpen, windowHeight]);

  const handleNextPress = useCallback(() => {
    if (!indexes) return;
    const nextPerson = indexes.personsInOrder.find((p) => {
      return !isRecorded(allResults, p.personId);
    });
    if (!nextPerson) {
      Alert.alert("No one left", "You have completed the turf! There's no one left to canvass.");
      return;
    }
    router.push({
      pathname: "/turfs/[turfId]/persons/[personId]",
      params: { turfId, personId: nextPerson.personId },
    });
  }, [indexes, allResults, turfId]);

  const handleStubPress = useCallback((action: string) => {
    Alert.alert("Coming soon", `The ${action} function is not implemented yet.`);
  }, []);

  const turfTitle = meta?.turfCode ? `Turf ${meta.turfCode}` : "Turf";

  useScreenNav({
    title: turfTitle,
    showBack: false,
    progressTurfId: turfId,
    bottomButtons: ["search", "list", "next", "mic"],
    onBottomPress: (action) => {
      if (action === "list") {
        sheetRef.current?.snapToIndex(sheetOpenRef.current ? 0 : 1);
      } else if (action === "next") {
        handleNextPress();
      } else {
        handleStubPress(action);
      }
    },
  });

  // The handle needs inline styles because @gorhom/bottom-sheet's
  // handleComponent doesn't support className.
  const renderHandle = useCallback(
    () => (
      <Pressable
        onPress={() => sheetRef.current?.snapToIndex(1)}
        style={{
          paddingTop: 14,
          paddingBottom: 22,
          alignItems: "center",
          backgroundColor: isDark ? "#141414" : "#fcfcfc",
          borderTopLeftRadius: 16,
          borderTopRightRadius: 16,
          shadowColor: "#000",
          shadowOffset: { width: 0, height: -2 },
          shadowOpacity: 0.1,
          shadowRadius: 4,
          // Android ignores shadow* props and elevation only casts downward,
          // so the tray's top edge gets a hairline instead. Zero-width bottom
          // keeps the side segments to just the corner arcs' run-out.
          ...(Platform.OS === "android" && {
            borderWidth: 1,
            borderBottomWidth: 0,
            borderColor: isDark ? "#333333" : "#e5e5e5",
          }),
        }}
      >
        <View
          style={{
            width: 40,
            height: 4,
            borderRadius: 2,
            backgroundColor: isDark ? "#444" : "#ccc",
          }}
        />
      </Pressable>
    ),
    [isDark],
  );

  const openBuilding = useCallback(
    (buildingId: string) => {
      router.push({
        pathname: "/turfs/[turfId]/buildings/[buildingId]",
        params: { turfId, buildingId },
      });
    },
    [turfId],
  );

  if (isLoading) {
    return (
      <View className="flex-1 items-center justify-center bg-background dark:bg-background-dark">
        <ActivityIndicator />
      </View>
    );
  }

  if (error) {
    return (
      <View className="flex-1 items-center justify-center bg-background dark:bg-background-dark p-5">
        <Text className="font-sans-bold text-destructive dark:text-destructive-dark pb-2 text-center">
          Failed to load turf
        </Text>
        <Text className="font-sans text-sm text-muted-foreground dark:text-muted-foreground-dark text-center">
          {String(error)}
        </Text>
      </View>
    );
  }
  if (!turfData || !indexes) {
    return (
      <View className="flex-1 items-center justify-center bg-background dark:bg-background-dark">
        <Text className="font-sans-bold text-destructive dark:text-destructive-dark text-center">
          Empty turf data
        </Text>
      </View>
    );
  }

  return (
    <View className="flex-1 bg-background dark:bg-background-dark">
      <View className="flex-1">
        <TurfMap
          turf={turfData}
          buildingRoles={buildingRoles}
          onBuildingPress={openBuilding}
          isDark={isDark}
          bottomInset={bottomInset}
        />
      </View>

      <BottomSheet
        ref={sheetRef}
        snapPoints={snapPoints}
        index={0}
        enableDynamicSizing={false}
        enablePanDownToClose={false}
        onChange={onSheetChange}
        backgroundStyle={{ backgroundColor: isDark ? "#141414" : "#fcfcfc" }}
        handleComponent={renderHandle}
      >
        <BottomSheetFlatList
          data={indexes.buildingsInOrder}
          keyExtractor={(b) => b.buildingId}
          contentContainerStyle={{ paddingBottom: 20 }}
          renderItem={({ item }) => (
            <BuildingRow
              building={item}
              allResults={allResults}
              onPress={() => openBuilding(item.buildingId)}
            />
          )}
          ListHeaderComponent={<View className="h-px bg-border dark:bg-border-dark" />}
          ItemSeparatorComponent={() => <View className="h-px bg-border dark:bg-border-dark" />}
        />
      </BottomSheet>
    </View>
  );
}

function BuildingRow({
  building,
  allResults,
  onPress,
}: {
  building: TurfDataBuilding;
  allResults: Map<string, PersonSummary>;
  onPress: () => void;
}) {
  const isDark = useAtomValue(themeAtom) === "dark";
  const iconColor = isDark ? "#ededed" : "#1b1b1b";
  const colors = useColors();
  const persons = building.doors.flatMap((d) => d.persons);
  const personCount = persons.length;
  const recordedCount = persons.filter((p) => isRecorded(allResults, p.personId)).length;
  const allRecorded = recordedCount > 0 && recordedCount === personCount;
  // Match the dot-coloring rule on the map: only color when fully recorded.
  const role = persons.some((p) => hasResponses(allResults, p.personId))
    ? "contacted"
    : "unavailable";
  const address = formatBuildingAddress(building);

  return (
    <Pressable
      onPress={onPress}
      className="flex-row items-center px-5 pt-4 pb-5 active:bg-faded dark:active:bg-faded-dark"
      android_ripple={{ color: "#eee" }}
    >
      <View className="flex-1">
        <Text className="font-sans-bold text-xl text-foreground dark:text-foreground-dark mb-1">
          {addressCase(address)}
        </Text>
        <View className="flex-row items-center gap-1.5 mt-1 mb-1">
          <Pill icon={<DoorClosed size={16} color={iconColor} strokeWidth={2.5} />}>
            {building.doors.length}
          </Pill>
          <Pill icon={<UserRound size={16} color={iconColor} strokeWidth={2.5} />}>
            {personCount}
          </Pill>
          <View className="flex-1" />
          {recordedCount > 0 && (
            <Pill
              style={allRecorded ? { backgroundColor: colors[role].background } : undefined}
              icon={
                <Check
                  size={16}
                  color={allRecorded ? colors[role].foreground : iconColor}
                  strokeWidth={2.5}
                />
              }
            >
              <Text style={allRecorded ? { color: colors[role].foreground } : null}>
                {recordedCount}
              </Text>
            </Pill>
          )}
        </View>
      </View>
    </Pressable>
  );
}

function formatBuildingAddress(b: TurfDataBuilding): string {
  // The data pipeline produces `street` as the canonical full
  // address line ("123 MAIN ST"); house number isn't tracked
  // separately on the blob.
  return (b.address.street ?? "").trim() || "Unknown address";
}
