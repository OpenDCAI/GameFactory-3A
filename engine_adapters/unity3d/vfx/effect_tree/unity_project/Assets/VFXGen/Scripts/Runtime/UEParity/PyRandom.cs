using System;
using System.Collections.Generic;

namespace VFXGen.UEParity
{
    /// <summary>
    /// Bit-exact port of CPython's <c>random.Random</c> (MT19937, Python 3.11) for the calls the UE
    /// tree compiler makes: random(), randrange/randint, choice, sample, uniform. The compiler seeds a
    /// fixed generator per branch (cards 5, bundle 3, mesh particles 23, ...), so reproducing the exact
    /// stream is what lets a Unity render scatter the same cards and rocks at the same places.
    /// </summary>
    public sealed class PyRandom
    {
        const int N = 624, M = 397;
        readonly uint[] mt = new uint[N];
        int mti = N + 1;

        public PyRandom(long seed)
        {
            ulong a = (ulong)Math.Abs(seed);
            var key = new List<uint>();
            do { key.Add((uint)(a & 0xffffffffUL)); a >>= 32; } while (a != 0);
            InitByArray(key.ToArray());
        }

        void InitGenrand(uint s)
        {
            mt[0] = s;
            for (mti = 1; mti < N; mti++)
                mt[mti] = unchecked(1812433253u * (mt[mti - 1] ^ (mt[mti - 1] >> 30)) + (uint)mti);
        }

        void InitByArray(uint[] key)
        {
            InitGenrand(19650218u);
            int i = 1, j = 0;
            int k = N > key.Length ? N : key.Length;
            for (; k > 0; k--)
            {
                mt[i] = unchecked((mt[i] ^ ((mt[i - 1] ^ (mt[i - 1] >> 30)) * 1664525u)) + key[j] + (uint)j);
                i++; j++;
                if (i >= N) { mt[0] = mt[N - 1]; i = 1; }
                if (j >= key.Length) j = 0;
            }
            for (k = N - 1; k > 0; k--)
            {
                mt[i] = unchecked((mt[i] ^ ((mt[i - 1] ^ (mt[i - 1] >> 30)) * 1566083941u)) - (uint)i);
                i++;
                if (i >= N) { mt[0] = mt[N - 1]; i = 1; }
            }
            mt[0] = 0x80000000u;
        }

        public uint GenrandUInt32()
        {
            uint y;
            if (mti >= N)
            {
                int kk;
                for (kk = 0; kk < N - M; kk++)
                {
                    y = (mt[kk] & 0x80000000u) | (mt[kk + 1] & 0x7fffffffu);
                    mt[kk] = mt[kk + M] ^ (y >> 1) ^ ((y & 1u) != 0 ? 0x9908b0dfu : 0u);
                }
                for (; kk < N - 1; kk++)
                {
                    y = (mt[kk] & 0x80000000u) | (mt[kk + 1] & 0x7fffffffu);
                    mt[kk] = mt[kk + (M - N)] ^ (y >> 1) ^ ((y & 1u) != 0 ? 0x9908b0dfu : 0u);
                }
                y = (mt[N - 1] & 0x80000000u) | (mt[0] & 0x7fffffffu);
                mt[N - 1] = mt[M - 1] ^ (y >> 1) ^ ((y & 1u) != 0 ? 0x9908b0dfu : 0u);
                mti = 0;
            }
            y = mt[mti++];
            y ^= y >> 11;
            y ^= (y << 7) & 0x9d2c5680u;
            y ^= (y << 15) & 0xefc60000u;
            y ^= y >> 18;
            return y;
        }

        /// <summary>random.random(): 53-bit float in [0, 1).</summary>
        public double Random()
        {
            uint a = GenrandUInt32() >> 5, b = GenrandUInt32() >> 6;
            return (a * 67108864.0 + b) * (1.0 / 9007199254740992.0);
        }

        public double Uniform(double a, double b) => a + (b - a) * Random();

        uint GetRandBits(int k) => GenrandUInt32() >> (32 - k);

        static int BitLength(long n)
        {
            int k = 0;
            while (n > 0) { k++; n >>= 1; }
            return k;
        }

        /// <summary>_randbelow_with_getrandbits(n), n &lt; 2^32.</summary>
        public long RandBelow(long n)
        {
            if (n <= 0) return 0;
            int k = BitLength(n);
            long r = GetRandBits(k);
            while (r >= n) r = GetRandBits(k);
            return r;
        }

        public long RandRange(long n) => RandBelow(n);

        public long RandInt(long a, long b) => a + RandBelow(b - a + 1);

        public T Choice<T>(IList<T> seq) => seq[(int)RandBelow(seq.Count)];

        /// <summary>random.sample(population, k) with CPython's pool / selection-set switch.</summary>
        public List<T> Sample<T>(IList<T> population, int k)
        {
            int n = population.Count;
            var result = new T[k];
            int setsize = 21;
            if (k > 5) setsize += (int)Math.Pow(4, Math.Ceiling(Math.Log(k * 3) / Math.Log(4)));
            if (n <= setsize)
            {
                var pool = new List<T>(population);
                for (int i = 0; i < k; i++)
                {
                    int j = (int)RandBelow(n - i);
                    result[i] = pool[j];
                    pool[j] = pool[n - i - 1];
                }
            }
            else
            {
                var selected = new HashSet<long>();
                for (int i = 0; i < k; i++)
                {
                    long j = RandBelow(n);
                    while (selected.Contains(j)) j = RandBelow(n);
                    selected.Add(j);
                    result[i] = population[(int)j];
                }
            }
            return new List<T>(result);
        }
    }
}
