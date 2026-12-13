using System;
using System.IO;
using System.Text.RegularExpressions;
using UnityEngine;

namespace A3Game.Save
{
    public static class PlayerSaveSlots
    {
        private const string Format = "a3game.save.v1";
        private static readonly Regex SlotName = new Regex(@"\A[a-z0-9_-]{1,48}\z");

        public static void Save(string slot, string state, int version = 1)
        {
            var path = SlotPath(slot);
            if (string.IsNullOrEmpty(state) || version < 1)
                throw new ArgumentException("Provide serialized state and a positive version");
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            var staging = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var writer = new BinaryWriter(File.Create(staging)))
                {
                    writer.Write(Format);
                    writer.Write(version);
                    writer.Write(state);
                }
                if (File.Exists(path))
                    File.Replace(staging, path, null);
                else
                    File.Move(staging, path);
            }
            finally
            {
                File.Delete(staging);
            }
        }

        public static string Load(string slot, out int version)
        {
            var path = SlotPath(slot);
            version = 0;
            try
            {
                using (var reader = new BinaryReader(File.OpenRead(path)))
                {
                    if (reader.ReadString() == Format)
                    {
                        var storedVersion = reader.ReadInt32();
                        var state = reader.ReadString();
                        if (storedVersion > 0 && state.Length > 0 && reader.BaseStream.Position == reader.BaseStream.Length)
                        {
                            version = storedVersion;
                            return state;
                        }
                    }
                }
            }
            catch (FileNotFoundException) { return null; }
            catch (DirectoryNotFoundException) { return null; }
            catch (Exception error) when (error is EndOfStreamException || error is FormatException)
            {
                throw new InvalidDataException("Invalid save: " + slot, error);
            }
            throw new InvalidDataException("Invalid save: " + slot);
        }

        private static string SlotPath(string slot)
        {
            if (slot == null || !SlotName.IsMatch(slot))
                throw new ArgumentException("Invalid save slot name", nameof(slot));
            return Path.Combine(Application.persistentDataPath, "a3game_saves", slot + ".save");
        }
    }
}
